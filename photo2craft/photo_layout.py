"""Build photo-led wall details and uniform materials on a measured block grid."""
from base64 import b64encode
from collections import defaultdict
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory
from typing import Literal
from urllib.error import HTTPError

import numpy as np
from PIL import Image, ImageDraw
from pydantic import Field, StrictInt, field_validator, model_validator

from .analyze import api_schema, generate_content, read_plan
from .clay import RESOLUTION, clay_yaw, project
from .compile import COLORS
from .gemini_auth import load_review_key
from .mesh import REVIEW_FORMAT, build_from_grid
from .model import Material, Model
from .refine import SurfaceRegion, apply_regions, numbered_view
from .surface_review import GEMINI_MODEL, JOB_FORMAT, draft_materials, load_grid, write_json
from .surfaces import exposed_levels, move_boundary, surface_steps
from .topology import keeps_connections
from .windows import Coordinate, candidate_walls, wall_panel, window_preview


class PhotoWindow(Model):
    name: str = Field(min_length=1, max_length=48)
    feature: Literal['window', 'door', 'opaque_panel'] = 'window'
    shape: Literal['rectangle', 'rises_left', 'rises_right']
    bounds: tuple[Coordinate, Coordinate, Coordinate, Coordinate]
    row: StrictInt | None = None

    @field_validator('shape', mode='before')
    @classmethod
    def normalize_rectangle(cls, value):
        return 'rectangle' if value == 'rect' else value

    @model_validator(mode='after')
    def validate_bounds(self):
        left, bottom, right, top = self.bounds
        if left >= right or bottom >= top:
            raise ValueError('window bounds must be ordered left, bottom, right, top')
        return self


class PhotoWall(Model):
    wall: StrictInt
    material: Material
    windows: list[PhotoWindow] = Field(max_length=16)


class RoofMaterial(Model):
    roof: StrictInt
    material: Material


class PhotoLayout(Model):
    wall_material: Material
    base_material: Material
    roof_material: Material
    roofs: list[RoofMaterial]
    walls: list[PhotoWall]


def measured_walls(original, grid, views):
    walls = []
    for view in views:
        for wall in candidate_walls(original, grid, view):
            u0, u1, _, _ = wall.bounds
            if any((wall.axis, wall.side) == (old.axis, old.side) and abs(wall.level - old.level) <= 1
                   and min(u1, old.bounds[1]) - max(u0, old.bounds[0]) >= .65 * min(u1 - u0, old.bounds[1] - old.bounds[0])
                   for old in walls):
                continue
            walls.append(wall)
    return dict(enumerate(walls, 1))


def roof_sections(occupied):
    levels = exposed_levels(occupied, 1, 1)
    candidates = set(map(tuple, np.argwhere(levels >= max(3, round(occupied.shape[1] * .42))).tolist()))
    groups = []
    while candidates:
        first = candidates.pop()
        group, todo = [first], [first]
        while todo:
            x, z = todo.pop()
            for neighbor in ((x + 1, z), (x - 1, z), (x, z + 1), (x, z - 1)):
                if neighbor in candidates and abs(levels[x, z] - levels[neighbor]) <= 1:
                    candidates.remove(neighbor)
                    todo.append(neighbor)
                    group.append(neighbor)
        if len(group) >= 8:
            groups.append(np.asarray(sorted(group)))
    return sorted(groups, key=lambda part: (-len(part), tuple(part[0])))


def wall_columns(occupied, wall):
    # Axes of a world X wall are (y,z); axes of a world Z wall are (x,y).
    levels = exposed_levels(occupied, wall.axis, wall.side)
    return levels.T if wall.axis == 0 else levels


def facade_level(occupied, wall):
    u0, u1, y0, y1 = wall.bounds
    levels = wall_columns(occupied, wall)[u0:u1, y0:y1]
    near = levels[(levels >= 0) & (np.abs(levels - wall.level) <= 1)]
    return int(np.bincount(near).argmax()) if len(near) else wall.level


def wall_blocks(cells, wall, levels):
    depth = np.broadcast_to(levels, len(cells))
    u, y = cells.T
    return np.column_stack((depth, y, u) if wall.axis == 0 else (u, y, depth))


def align_facades(occupied, walls, depths):
    result = occupied
    counts = surface_steps(result, depths)
    for wall in walls:
        u0, u1, y0, y1 = wall.bounds
        target = facade_level(result, wall)
        levels = wall_columns(result, wall)
        patch = levels[u0 + 1:u1 - 1, y0 + 1:y1 - 1]
        local = np.argwhere((patch >= 0) & (np.abs(patch - target) == 1))
        if not len(local):
            continue
        cells = local + (u0 + 1, y0 + 1)
        candidate = result.copy()
        move_boundary(candidate, wall.axis, wall.side, cells[:, ::-1] if wall.axis == 0 else cells,
                      np.full(len(cells), target))
        next_counts = surface_steps(candidate, depths)
        if all(new <= old for new, old in zip(next_counts, counts)) and keeps_connections(result, candidate):
            result, counts = candidate, next_counts
    return result


def grouped_sills(windows):
    rows = defaultdict(list)
    for window in windows:
        if window.row is not None and window.shape == 'rectangle':
            rows[window.row].append(window.bounds)
    return {row: tuple(np.rint(np.median(np.array(bounds)[:, [1, 3]], axis=0)).astype(int))
            for row, bounds in rows.items()}


def window_grid(window, wall, row=None):
    u0, u1, y0, y1 = wall.bounds
    left, bottom, right, top = window.bounds
    if row is not None:
        bottom, top = row
    if wall.reverse_u:
        left, right = 1000 - right, 1000 - left
    margins = np.rint(np.array([left, bottom, right, top]) * ((u1-u0)/1000, (y1-y0)/1000,
                                                            (u1-u0)/1000, (y1-y0)/1000)).astype(int)
    x0, v0, x1, v1 = margins + (u0, y0, u0, y0)
    if x1 <= x0 or v1-v0 < 2 or (window.shape != 'rectangle' and x1-x0 < 3):
        raise ValueError('window_too_small')
    width, height = x1-x0, v1-v0
    mask = np.ones((width, height), dtype=bool)
    if window.shape != 'rectangle':
        rise = np.rint(np.linspace(0, height - 1, width)).astype(int)
        if (window.shape == 'rises_left') != wall.reverse_u:
            rise = rise[::-1]
        mask = np.arange(height)[None] <= rise[:, None]
    padding = np.pad(mask, 1)
    interior = (padding[:-2, 1:-1] & padding[2:, 1:-1] & padding[1:-1, :-2] & padding[1:-1, 2:]) & mask
    if not interior.any() and window.shape != 'rectangle':
        interior[1:-1] = mask[1:-1]
    elif not interior.any() and width >= 3:
        interior[1:-1] = True
    elif not interior.any() and height >= 3:
        interior[:, 1:-1] = True
    elif not interior.any():
        interior[:] = True
    return np.argwhere(mask) + (x0, v0), interior[mask]


def apply_photo_layout(original, depths, regions, walls, roofs, layout):
    wall_ids = [wall.wall for wall in layout.walls]
    roof_ids = [roof.roof for roof in layout.roofs]
    if (len(set(wall_ids)) != len(wall_ids) or not set(wall_ids) <= walls.keys()
            or len(set(roof_ids)) != len(roof_ids) or not set(roof_ids) <= set(range(1, len(roofs) + 1))):
        raise ValueError('사진 배치 응답에 중복되거나 표시되지 않은 벽·지붕 번호가 있습니다.')
    certain = {i for i, region in enumerate(regions, 1) if region.kind in {'footing', 'roof', 'floor'}}
    occupied, surface_report = apply_regions(original, depths, regions, certain)
    occupied = align_facades(occupied, [walls[number] for number in wall_ids], depths)

    colors = np.full(occupied.shape, layout.wall_material, dtype='<U19')
    base = max(1, round(occupied.shape[1] * .12))
    colors[:, :base, :] = layout.base_material
    levels = exposed_levels(occupied, 1, 1)
    roof_materials = {roof.roof: roof.material for roof in layout.roofs}
    for number, part in enumerate(roofs, 1):
        x, z = part.T
        y = levels[x, z]
        value = roof_materials.get(number, layout.roof_material)
        valid = y > base
        colors[x[valid], y[valid], z[valid]] = value
        rim = (y > base + 1) & occupied[x, np.maximum(y - 1, 0), z]
        colors[x[rim], y[rim] - 1, z[rim]] = value

    # Apply a different wall finish only where the selected broad wall exists.
    for description in layout.walls:
        wall = walls[description.wall]
        u0, u1, y0, y1 = wall.bounds
        levels = wall_columns(occupied, wall)
        supported = (levels >= 0) & (np.abs(levels - wall.level) <= 1)
        floor = max(base, y0)
        cells = np.argwhere(supported[u0:u1, floor:y1]) + (u0, floor)
        coords = wall_blocks(cells, wall, levels[tuple(cells.T)])
        wall_only = colors[tuple(coords.T)] == layout.wall_material
        colors[tuple(coords[wall_only].T)] = description.material

    before_windows = colors.copy()
    claimed = np.zeros_like(occupied)
    applied, skipped, panels = [], [], []
    for description in layout.walls:
        wall = walls[description.wall]
        windows = [window for window in description.windows if window.feature == 'opaque_panel'
                   or (window.feature == 'window' and window.name.casefold() not in {'door', 'panel', 'opaque_panel'})]
        rows = grouped_sills(windows)
        for window in windows:
            record = {'name': window.name, 'wall': description.wall, 'view': wall.view, 'shape': window.shape}
            try:
                cells, glass = window_grid(window, wall, rows.get(window.row) if window.shape == 'rectangle' else None)
                if window.feature == 'opaque_panel':
                    glass[:] = False
                levels = wall_columns(occupied, wall)[tuple(cells.T)]
                target = facade_level(occupied, wall)
                if np.any((levels < 0) | (np.abs(levels - target) > 1)):
                    raise ValueError('window_leaves_wall')
                coords = wall_blocks(cells, wall, target)
                key = tuple(coords.T)
                shared = claimed[key]
                if (shared & (glass | (colors[key] == 'glass'))).any():
                    raise ValueError('window_overlaps_another')
                candidate = occupied.copy()
                move_boundary(candidate, wall.axis, wall.side, cells[:, ::-1] if wall.axis == 0 else cells,
                              np.full(len(cells), target))
                if not keeps_connections(occupied, candidate):
                    raise ValueError('window_breaks_surface')
            except ValueError as exc:
                skipped.append({**record, 'reason': str(exc)})
                continue
            occupied = candidate
            claimed[key] = True
            colors[key] = np.where(glass, 'glass', 'black_concrete')
            placed = panels if window.feature == 'opaque_panel' else applied
            placed.append({**record, 'grid_bounds': [*cells.min(axis=0).tolist(), *cells.max(axis=0).tolist()],
                           'plane': target, 'glass_blocks': int(glass.sum()), 'frame_blocks': int((~glass & ~shared).sum())})
    return occupied, before_windows, colors, {'applied': applied, 'panels': panels, 'skipped': skipped}, surface_report


def image_part(image):
    buffer = BytesIO()
    image.convert('RGB').save(buffer, format='JPEG', quality=94)
    return {'inlineData': {'mimeType': 'image/jpeg', 'data': b64encode(buffer.getvalue()).decode('ascii')}}


def front_wall_panel(clay, wall, grid, number):
    u0, u1, y0, y1 = wall.bounds
    scale = 420 / max(u1-u0, y1-y0)
    w, h = round((u1-u0) * scale), round((y1-y0) * scale)
    u = u0 + (np.arange(w) + .5) / w * (u1-u0)
    if wall.reverse_u:
        u = u[::-1]
    y = y1 - (np.arange(h) + .5) / h * (y1-y0)
    uu, yy = np.meshgrid(u, y)
    points = np.zeros((h, w, 3))
    points[..., 1] = yy
    points[..., 2 - wall.axis] = uu
    points[..., wall.axis] = wall.level + wall.side
    source = np.asarray(clay.convert('RGB'))
    pixels = project(grid.world_points(points), clay_yaw(wall.view)) / RESOLUTION
    ix = np.clip(np.rint(pixels[..., 0] * (source.shape[1] - 1)).astype(int), 0, source.shape[1] - 1)
    iy = np.clip(np.rint(pixels[..., 1] * (source.shape[0] - 1)).astype(int), 0, source.shape[0] - 1)
    left, top = 46, 30
    panel = Image.new('RGB', (w + left + 22, h + top + 28), '#192026')
    panel.paste(Image.fromarray(source[iy, ix]), (left, top))
    draw = ImageDraw.Draw(panel)
    draw.text((left, 8), f'Wall W{number} | local grid coordinates', fill='white')
    for tick in (0, 250, 500, 750, 1000):
        x, y = left + round(w * tick / 1000), top + round(h * (1 - tick / 1000))
        draw.line((x, top, x, top+h), fill='#6b9da4')
        draw.line((left, y, left+w, y), fill='#6b9da4')
        draw.text((x, top+h+8), str(tick), fill='white', anchor='mt')
        draw.text((left-5, y), str(tick), fill='white', anchor='rm')
    return panel


def request_photo_layout(directory, original, grid, views, walls, roofs, texture):
    key = load_review_key()
    if not key:
        raise ValueError('gemini-auth로 무료 프로젝트의 API 키를 등록해 주세요. 검토 초안은 저장되어 있습니다.')
    prompt = (
        'Plan the Minecraft building using the FIRST image, the original photo, as the deciding reference. '
        'Clay and the block views show measured facade positions, roof massing, and approximate color cues. '
        'Give the actual base, exterior wall, and roof finish as Minecraft block names from this list: '
        + ', '.join(COLORS) + '. Use one material for the same continuous exterior finish across sun and shadow. '
        'Use different roof or wall colors only for visibly different finishes in the ORIGINAL photo. '
        'Prefer masonry or concrete for rendered walls, and dark tiles for metal or shingle roofs. '
        'The numbered wall panels each have a separate front-facing image and numeric grid. Locate windows '
        'in the original photo first, then match them to the correct wall panel. Keep windows on neighboring '
        'walls separate even when they touch in the photo. Use a separate walls entry for each matched wall. '
        'Return straight rectangular windows with bounds [left, bottom, right, top], in local wall units 0 to 1000. '
        'Read bounds from the axes on the individual W panel, with X increasing right and Y increasing upward. '
        'The bounds are local to each panel. Use outer frame bounds. Use rises_right or rises_left only '
        'for a real right triangle, according to which end of the diagonal is higher in the labeled view. '
        'The only allowed shape values are the exact strings rectangle, rises_left, and rises_right. '
        'Include only architectural window openings seen in the original photo. Set feature to window for glass. '
        'Exclude exterior entrance doors, joints, and openings visible only in Clay. '
        'Count a continuous frame as one opening, even when divided into two or more glass panes by narrow mullions. '
        'Return the entire upper triangular opening as one triangle and the entire tall glazing beneath it as one '
        'rectangle when visible. The rectangle and triangle often have matching horizontal bounds. '
        'Separate glass groups across broad, dark solid divisions. A dark opaque section within the same continuous '
        'window frame can be returned as feature opaque_panel with the same row as its adjoining glass groups. '
        'If multiple rectangular windows have the same photo sill and top, give them the same row integer. '
        'Use null row for standalone windows. Use [] for roof overrides if all roofs share a finish.'
    )
    parts = [{'text': prompt}, {'inlineData': {'mimeType': 'image/jpeg',
                                               'data': b64encode((directory / 'photo.jpg').read_bytes()).decode('ascii')}}]
    levels = exposed_levels(original, 1, 1)
    empty = np.empty((0, 3), dtype=int)
    sections = [SurfaceRegion('roof', 1, 1, np.insert(part, 1, levels[tuple(part.T)], axis=1), empty, empty)
                for part in roofs[:8]]
    for view in views:
        shown = [(number, wall) for number, wall in walls.items() if wall.view == view]
        if shown:
            parts.append({'text': f'Clay view {view}. Labeled wall IDs: {[number for number, _ in shown]}.'})
            with Image.open(directory / 'clay' / f'view-{view:02d}.jpg') as clay:
                parts.append(image_part(wall_panel(clay, shown)))
                for number, wall in shown:
                    parts.append({'text': f'Wall W{number} grid alone. Read window bounds for wall {number} here.'})
                    parts.append(image_part(front_wall_panel(clay, wall, grid, number)))
    numbered, roof_ids = numbered_view(original, sections, grid, clay_yaw(views[0]))
    parts.append({'text': f'This block view labels roof sections with IDs {roof_ids}.'})
    parts.append(image_part(numbered))
    if texture is not None:
        colored, _ = numbered_view(original, [], grid, clay_yaw(views[0]), materials=texture)
        parts.append({'text': 'This GLB texture view is a color reference only. It includes shadow artifacts.'})
        parts.append(image_part(colored))
    payload = {'contents': [{'role': 'user', 'parts': parts}], 'generationConfig': {
        'responseMimeType': 'application/json', 'responseSchema': api_schema(PhotoLayout),
        'temperature': .1, 'maxOutputTokens': 2400}}
    try:
        return generate_content(payload, GEMINI_MODEL, key)
    except HTTPError as exc:
        raise ValueError(f'Gemini HTTP {exc.code}. 검토 초안이 저장되어 있습니다.') from None
    except OSError:
        raise ValueError('Gemini에 연결할 수 없습니다. 검토 초안이 저장되어 있습니다.') from None


def finish_photo_layout(directory, *, response_path=None, views=None):
    job = json.loads((directory / 'review.json').read_text(encoding='utf-8'))
    if job.get('format') != JOB_FORMAT:
        raise ValueError('보정 검토 초안 형식이 올바르지 않습니다.')
    out = directory / 'result'
    if out.exists():
        raise ValueError('이 초안의 결과가 이미 있습니다.')
    mesh = directory / 'model.glb'
    if sha256(mesh.read_bytes()).hexdigest() != job['mesh_sha256']:
        raise ValueError('검토 초안의 GLB가 변경되었습니다.')
    aligned = {view['index'] for view in job['views'] if view['matched']}
    views = list(dict.fromkeys(views or sorted(aligned)))
    if not views or not set(views) <= aligned:
        raise ValueError('GLB와 정렬된 Clay 시점을 지정해 주세요.')
    _, _, grid, original, depths, regions = load_grid(mesh, job['extent'], job['front_yaw'])
    texture = draft_materials(mesh, grid)
    walls, roofs = measured_walls(original, grid, views), roof_sections(original)
    pending = directory / 'photo-layout-response.json'
    if response_path is not None:
        response = json.loads(response_path.read_text(encoding='utf-8-sig'))
    elif pending.is_file():
        saved = json.loads(pending.read_text(encoding='utf-8'))
        if saved.get('views') != views:
            raise ValueError('기존 Gemini 응답을 받은 Clay 시점으로 다시 실행해 주세요.')
        response = saved['response']
    else:
        response = request_photo_layout(directory, original, grid, views, walls, roofs, texture)
        with TemporaryDirectory(prefix='.photo-layout-response-', dir=directory) as work:
            saved = Path(work) / pending.name
            write_json(saved, {'views': views, 'response': response})
            saved.replace(pending)
    layout = read_plan(response, PhotoLayout)
    final, before_windows, colors, windows, report = apply_photo_layout(original, depths, regions, walls, roofs, layout)
    windows['views'] = views
    before, after = build_from_grid(original, texture), build_from_grid(final, colors)
    with TemporaryDirectory(prefix='.photo-layout-', dir=directory) as work:
        stage = Path(work) / 'result'
        stage.mkdir()
        copyfile(directory / 'photo.jpg', stage / 'photo.jpg')
        copytree(directory / 'clay', stage / 'clay')
        write_json(stage / 'blocks-before.json', before.as_dict())
        write_json(stage / 'blocks.json', after.as_dict())
        write_json(stage / 'gemini-response.json', response)
        write_json(stage / 'mesh-review.json', {
            **job, 'format': REVIEW_FORMAT, 'photo': 'photo.jpg', 'size': grid.size.tolist(),
            'before_count': len(before.blocks), 'after_count': len(after.blocks),
            'gemini': {'source': 'replay' if response_path else 'api', **report}, 'windows': windows,
            'photo_layout': layout.model_dump(mode='json'),
            'correction': {'added': int(np.count_nonzero(final & ~original)),
                           'removed': int(np.count_nonzero(original & ~final))},
        })
        window_preview(directory / 'photo.jpg', directory / 'clay', final, grid, before_windows, colors,
                       windows).save(stage / 'windows-preview.jpg', quality=94)
        stage.rename(out)
    print(f'사진 기준 배치 - 창문 {len(windows["applied"])}개 적용, {out}')
