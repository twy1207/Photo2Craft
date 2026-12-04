"""Prepare a resumable Clay review and finish it using Gemini decisions."""
from base64 import b64encode
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory
from urllib.error import HTTPError

import numpy as np
from PIL import Image, ImageDraw, ImageOps
from pydantic import Field, StrictInt

from .analyze import api_schema, generate_content, read_plan
from .clay import RESOLUTION, clay_alignment, render_local_views
from .compile import COLORS
from .floor import apply_floor_plan
from .gemini_auth import load_review_key
from .mesh import REVIEW_FORMAT, build_from_grid, clay_images, grid_coordinates, load_geometry, load_mesh, voxelize
from .model import Material, Model
from .posts import straighten_posts
from .refine import apply_regions, numbered_view, surface_regions
from .surfaces import mesh_depths
from .textures import final_materials, material_regions, texture_materials
from .windows import FacadeWindows, candidate_walls, paint_windows, wall_crop, wall_panel, window_preview

JOB_FORMAT = 'photo2craft-surface-review-v1'
GEMINI_MODEL = 'gemini-3.5-flash-lite'


class MaterialChoice(Model):
    region: StrictInt
    block: Material


class Decisions(Model):
    flatten: list[StrictInt]
    materials: list[MaterialChoice]


class WindowDecisions(Decisions):
    facades: list[FacadeWindows] = Field(max_length=4)


def write_json(path, document):
    path.write_text(json.dumps(document, ensure_ascii=False) + '\n', encoding='utf-8')


def load_grid(mesh, extent, front_yaw):
    vertices, faces = load_geometry(mesh)
    positions, grid = grid_coordinates(vertices, front_yaw, extent)
    original = voxelize(positions, faces, grid.size)
    depths = mesh_depths(positions, faces, grid.size)
    return vertices, faces, grid, original, depths, surface_regions(original, depths)


def draft_materials(path, grid):
    mesh = load_mesh(path, materials=True)
    positions = (mesh.vertices @ grid.rotation - grid.minimum) * grid.scale
    return texture_materials(mesh, positions, grid.size)


def review_views(aligned, original, regions, grid, materials, color_regions):
    choices = []
    for yaw, _, view in aligned:
        image, visible = numbered_view(original, regions, grid, yaw)
        color, color_visible = (numbered_view(original, color_regions, grid, yaw, materials=materials)
                                if materials is not None else (None, []))
        choices.append((view['index'], image, set(visible), color, set(color_visible)))
    selected, covered, color_covered = [], set(), set()
    while choices and len(selected) < 4:
        index = max(range(len(choices)), key=lambda i: (len(choices[i][2] - covered),
                                                       len(choices[i][4] - color_covered)))
        entry = choices.pop(index)
        selected.append(entry)
        covered.update(entry[2])
        color_covered.update(entry[4])
    return selected, covered, color_covered


def review_panel(clay, numbered, color, *, reference='Clay'):
    panel = Image.new('RGB', (RESOLUTION * (3 if color is not None else 2), RESOLUTION + 24), (26, 31, 38))
    with Image.open(clay) as source:
        panel.paste(source.convert('RGB').resize((RESOLUTION, RESOLUTION)), (0, 24))
    panel.paste(numbered, (RESOLUTION, 24))
    draw = ImageDraw.Draw(panel)
    draw.text((8, 5), reference, fill='white')
    draw.text((RESOLUTION + 8, 5), 'Block draft with region numbers', fill='white')
    if color is not None:
        panel.paste(color, (2 * RESOLUTION, 24))
        draw.text((2 * RESOLUTION + 8, 5), 'Texture draft with material numbers', fill='white')
    return panel


def prepare_review(mesh, out, *, photo, clay=None, extent, front_yaw):
    if out.exists():
        raise ValueError('새 검토 폴더를 지정해 주세요.')
    vertices, faces, grid, original, _, regions = load_grid(mesh, extent, front_yaw)
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.surface-review-', dir=out.parent) as work:
        prepared = Path(work) / 'prepared'
        (prepared / 'panels').mkdir(parents=True)
        clay_out = prepared / 'clay'
        if clay is None:
            paths = render_local_views(vertices, faces, clay_out)
            view_source = 'local_glb'
        else:
            paths = clay_images(clay)
            clay_out.mkdir()
            for index, source in paths.items():
                copyfile(source, clay_out / f'view-{index:02d}.jpg')
            view_source = 'provided_clay'
        alignment, aligned = clay_alignment(grid, vertices, faces, paths, front_yaw)
        if not aligned:
            raise ValueError('GLB와 미리보기 시점을 일치시키지 못했습니다.')
        materials = draft_materials(mesh, grid)
        color_regions = material_regions(original, materials)
        views, visible, color_visible = review_views(aligned, original, regions, grid, materials, color_regions)
        job = {'format': JOB_FORMAT, 'mesh_sha256': sha256(mesh.read_bytes()).hexdigest(),
               'extent': extent, 'front_yaw': front_yaw % 360, 'view_source': view_source,
               'regions': [region.description(number) for number, region in enumerate(regions, 1)],
               'material_regions': [region.description(number) for number, region in enumerate(color_regions, 1)],
               'material_reviewable': sorted(color_visible), 'texture_sampled': materials is not None,
               'reviewable': sorted(visible), 'panels': [entry[0] for entry in views], **alignment}
        copyfile(mesh, prepared / 'model.glb')
        with Image.open(photo) as source:
            picture = ImageOps.exif_transpose(source).convert('RGB')
            picture.thumbnail((1280, 1280))
            picture.save(prepared / 'photo.jpg', quality=94)
        reference = 'Local GLB preview' if view_source == 'local_glb' else 'Clay'
        for index, numbered, _, color, _ in views:
            panel = review_panel(paths[index], numbered, color, reference=reference)
            panel.save(prepared / 'panels' / f'view-{index:02d}.jpg', quality=95)
        write_json(prepared / 'review.json', job)
        write_json(prepared / 'blocks-before.json', build_from_grid(original, materials).as_dict())
        prepared.rename(out)
    print(f'Gemini 검토 대기 - 보이는 후보 {len(visible)}개, {out}')


def request_review(directory, job, walls=None):
    key = load_review_key()
    if not key:
        raise ValueError('gemini-auth로 무료 프로젝트의 API 키를 등록해 주세요. 검토 초안은 저장되어 있습니다.')
    prompt = (
        'Review this architectural block draft. The first image is the source photo. Each following image '
        'shows a geometry preview and the same view of the blocks. Bare numbers identify locally fitted surface regions. '
        'Return only region IDs that should be flattened to the existing fitted plane. '
        'Keep uniform sloped roofs, and preserve intentional steps, roof edges, windows, terrace levels and balconies. '
        'Approve a footing region only for a gap beneath a wall on the same supported base. '
        'Leave out any region with unclear evidence or visible structural detail that the correction could cover. '
        'Use only these geometry candidates for flatten: '
        + json.dumps([region for region in job['regions'] if region['region'] in job['reviewable']])
        + '\nIf the texture draft is shown, labels M1, M2, etc. refer to material regions. '
        'Suggest a replacement only when the whole visible region clearly represents that material. '
        'Use the integer after M as region and a name from this palette: ' + ', '.join(COLORS)
        + '\nUse only these candidates for materials: '
        + json.dumps([region for region in job['material_regions'] if region['region'] in job['material_reviewable']])
    )
    paths = [directory / 'photo.jpg', *(directory / 'panels' / f'view-{index:02d}.jpg' for index in job['panels'])]
    parts = [{'text': prompt}]
    parts.extend({'inlineData': {'mimeType': 'image/jpeg', 'data': b64encode(path.read_bytes()).decode('ascii')}}
                 for path in paths)
    if walls is not None:
        parts.append({'text': (
            'Window task: Scan visible facades in the FIRST image (source photo). Include separate windows on '
            'each floor and wing, including small windows with a recognizable frame. '
            'In the Clay wall reference panels below, outlined quadrilaterals W1, W2, etc. are actual wall surfaces. '
            'For a matching wall, return its integer number in wall. In the FIRST image, find the window and '
            'return the full outer outline (polygon), including the frame. Match the same window in a standalone '
            'wall crop below when available. If visible there, return its outer outline as crop_polygon and set '
            'photo_corners to null for that wall. For a triangular window, return its true three corners: the '
            'low end of the slope and the upper and lower ends of the tall side. Exclude doors and wall trim. '
            'For each polygon use perimeter order, [x, y] normalized to 0..1000 relative to its own image. '
            'Use crop coordinates only in crop_polygon. Use first-image coordinates only in polygon and photo_corners. '
            'If a matching window is not visible in the crop, use a null crop_polygon and provide four source-photo '
            'photo_corners corresponding to the labeled wall corners .1, .2, .3, .4. These are the two wall-to-eave '
            'corners and the two wall-to-base corners on the same facade, outside the windows. '
            'Describe each physical window once. Return confident windows from all visible matching walls.'
        )})
        views = sorted({wall.view for wall in walls.values()})
        for view in views:
            shown = [(number, wall) for number, wall in walls.items() if wall.view == view]
            parts.append({'text': f'Clay view {view}, showing wall IDs {[number for number, _ in shown]}.'})
            with Image.open(directory / 'clay' / f'view-{view:02d}.jpg') as image:
                buffer = BytesIO()
                wall_panel(image, shown).save(buffer, format='JPEG', quality=94)
                parts.append({'inlineData': {'mimeType': 'image/jpeg', 'data': b64encode(buffer.getvalue()).decode('ascii')}})
                if len(views) <= 2:
                    for number, wall in shown:
                        parts.append({'text': f'Standalone crop for W{number}. Normalize crop_polygon within this image.'})
                        buffer = BytesIO()
                        wall_crop(image, wall).save(buffer, format='JPEG', quality=95)
                        parts.append({'inlineData': {'mimeType': 'image/jpeg', 'data': b64encode(buffer.getvalue()).decode('ascii')}})
    schema = WindowDecisions if walls is not None else Decisions
    payload = {'contents': [{'role': 'user', 'parts': parts}],
               'generationConfig': {'responseMimeType': 'application/json', 'responseSchema': api_schema(schema),
                                    'temperature': .1, 'maxOutputTokens': 2048}}
    try:
        return generate_content(payload, GEMINI_MODEL, key)
    except HTTPError as exc:
        raise ValueError(f'Gemini HTTP {exc.code}. 검토 초안이 저장되어 있습니다.') from None
    except OSError:
        raise ValueError('Gemini에 연결할 수 없습니다. 검토 초안이 저장되어 있습니다.') from None


def finish_review(directory, *, response_path=None, window_views=None, regularize_posts=False, floor_plan=None):
    job = json.loads((directory / 'review.json').read_text(encoding='utf-8'))
    if job.get('format') != JOB_FORMAT:
        raise ValueError('보정 검토 초안 형식이 올바르지 않습니다.')
    if window_views is not None:
        aligned = {view['index'] for view in job['views'] if view['matched']}
        window_views = list(dict.fromkeys(window_views)) or sorted(aligned)
        if not set(window_views) <= aligned:
            raise ValueError('창문 검토는 GLB와 정렬된 Clay 시점을 지정해 주세요.')
    out = directory / 'result'
    if out.exists():
        raise ValueError('이 초안의 최종 결과가 이미 있습니다.')
    mesh = directory / 'model.glb'
    if sha256(mesh.read_bytes()).hexdigest() != job['mesh_sha256']:
        raise ValueError('검토 초안의 GLB가 변경되었습니다.')
    vertices, faces, grid, original, depths, regions = load_grid(mesh, job['extent'], job['front_yaw'])
    if floor_plan is not None:
        floor_plan.validate_grid(original.shape)
    if [region.description(number) for number, region in enumerate(regions, 1)] != job['regions']:
        raise ValueError('검토 영역이 변경되었습니다. 초안을 다시 만들어 주세요.')
    materials = draft_materials(mesh, grid)
    color_regions = material_regions(original, materials)
    if [region.description(number) for number, region in enumerate(color_regions, 1)] != job['material_regions']:
        raise ValueError('검토용 재질 영역이 변경되었습니다. 초안을 다시 만들어 주세요.')
    walls = None
    if window_views is not None:
        walls = dict(enumerate((wall for view in window_views for wall in candidate_walls(original, grid, view)), 1))
    response = (json.loads(response_path.read_text(encoding='utf-8-sig')) if response_path
                else request_review(directory, job, walls))
    decisions = read_plan(response, WindowDecisions if window_views is not None else Decisions)
    chosen = set(decisions.flatten)
    if len(chosen) != len(decisions.flatten) or not chosen.issubset(job['reviewable']):
        raise ValueError('Gemini가 중복되었거나 미리보기에서 확인할 수 없는 영역을 선택했습니다.')
    replacements = {choice.region: choice.block for choice in decisions.materials}
    if len(replacements) != len(decisions.materials) or not replacements.keys() <= set(job['material_reviewable']):
        raise ValueError('Gemini가 중복되었거나 미리보기에서 확인할 수 없는 재질 영역을 선택했습니다.')
    final, report = apply_regions(original, depths, regions, chosen)
    floor_report = {}
    if floor_plan is not None:
        final, floor_report['floor_correction'] = apply_floor_plan(final, original, depths, floor_plan)
    revised_materials = final_materials(materials, original, final, color_regions, replacements)
    windows = {}
    if walls is not None:
        before_windows = revised_materials
        revised_materials, window_report = paint_windows(final, grid, revised_materials, decisions.facades, walls)
        anchors = [{'wall': number, 'view': wall.view,
                    'clay_corners': np.rint(wall.corners * 1000).astype(int).tolist()} for number, wall in walls.items()]
        windows = {'windows': {'views': window_views, 'walls': anchors, **window_report}}
    post_report = {}
    if regularize_posts:
        positions = (vertices @ grid.rotation - grid.minimum) * grid.scale
        glass = (revised_materials == 'glass') if revised_materials is not None else None
        final, post_report['posts'] = straighten_posts(final, original, positions, faces,
                                                        protected=glass)
    original_build = build_from_grid(original, materials)
    final_build = build_from_grid(final, revised_materials)
    with TemporaryDirectory(prefix='.surface-result-', dir=directory) as work:
        stage = Path(work) / 'result'
        stage.mkdir()
        copytree(directory / 'clay', stage / 'clay')
        copyfile(directory / 'photo.jpg', stage / 'photo.jpg')
        write_json(stage / 'blocks-before.json', original_build.as_dict())
        write_json(stage / 'blocks.json', final_build.as_dict())
        write_json(stage / 'gemini-response.json', response)
        if windows:
            window_preview(directory / 'photo.jpg', directory / 'clay', final, grid,
                           before_windows, revised_materials, windows['windows']).save(stage / 'windows-preview.jpg', quality=94)
        write_json(stage / 'mesh-review.json', {
            **job, **windows, **post_report, **floor_report, 'format': REVIEW_FORMAT, 'photo': 'photo.jpg',
            'size': grid.size.tolist(),
            'before_count': len(original_build.blocks), 'after_count': len(final_build.blocks),
            'gemini': {'source': 'replay' if response_path else 'api', 'selected': sorted(chosen),
                       'replacements': replacements, **report},
            'correction': {'added': int(np.count_nonzero(final & ~original)),
                           'removed': int(np.count_nonzero(original & ~final))},
        })
        stage.rename(out)
    print(f'보정 결과 - {len(report["applied"])}개 영역 적용, {out}')
