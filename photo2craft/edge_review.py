"""Review straight-run gaps in a saved GLB conversion and reuse the local viewer."""

from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image

from .clay import RESOLUTION, clay_yaw, project
from .edge_details import candidate_details, write_panels
from .edges import apply_edge_gaps, find_edge_gaps
from .feature_review import protect_through_air, through_apertures
from .java_export import checked_blocks
from .mesh import PHOTO_FORMATS, REVIEW_FORMAT, grid_coordinates, load_geometry, voxelize
from .refine import SurfaceRegion, numbered_view
from .surface_review import write_json
from .surfaces import mesh_depths


EDGE_REVIEW_FORMAT = 'photo2craft-edge-review-v1'


def review_edges(directory: Path, mesh: Path, out: Path, *, selected=(), views=None, scan_path=None):
    if out.exists():
        raise ValueError('새 직선 보정 결과 폴더를 지정해 주세요.')
    if selected and scan_path is None:
        raise ValueError('--select와 함께 검토한 edge-candidates.json을 --from-scan에 지정해 주세요.')
    report = json.loads((directory / 'mesh-review.json').read_text(encoding='utf-8-sig'))
    if not isinstance(report, dict) or report.get('format') != REVIEW_FORMAT:
        raise ValueError('GLB 변환 결과 폴더를 지정해 주세요.')
    if sha256(mesh.read_bytes()).hexdigest() != report.get('mesh_sha256'):
        raise ValueError('블록 결과를 만든 것과 같은 GLB를 지정해 주세요.')
    source = (directory / 'blocks.json').read_bytes()
    references = tuple(review_references(report))
    inputs = {'blocks_sha256': sha256(source).hexdigest(), 'mesh_sha256': report['mesh_sha256'],
              'extent': report['extent'], 'front_yaw': report['front_yaw'], 'size': report['size'],
              'views': report['views'],
              'references': {name.as_posix(): sha256((directory / name).read_bytes()).hexdigest()
                             for name in references}}
    scan = load_edge_scan(scan_path, inputs) if scan_path is not None else None
    vertices, faces = load_geometry(mesh)
    positions, grid = grid_coordinates(vertices, report['front_yaw'], report['extent'])
    if report.get('size') != grid.size.tolist():
        raise ValueError('저장된 블록 격자가 GLB와 일치하지 않습니다.')
    scene = json.loads(source.decode('utf-8-sig'))
    blocks = checked_blocks(scene)
    cells = np.array(list(blocks))
    if (cells >= grid.size).any():
        raise ValueError('변환 격자를 벗어난 편집 블록이 있습니다.')
    occupied = np.zeros(grid.size, dtype=bool)
    occupied[tuple(cells.T)] = True

    draft = voxelize(positions, faces, grid.size)
    air = np.zeros_like(draft)
    apertures = through_apertures(draft, mesh_depths(positions, faces, grid.size))
    protect_through_air(air, apertures)
    gaps = find_edge_gaps(occupied, blocks, air)
    records = [{'id': index, **asdict(gap), 'cells': [list(cell) for cell in gap.cells], 'step': list(gap.step)}
               for index, gap in enumerate(gaps, 1)]
    if scan is not None:
        check_reviewed_candidates(scan, records, selected)
    added, decisions = apply_edge_gaps(occupied, gaps, selected)
    if views is None:
        views = report.get('windows', {}).get('views') or report.get('panels') or [2, 3]
        views = views[:2]
    views = list(dict.fromkeys(views))

    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.edge-review-', dir=out.parent) as work:
        stage = Path(work) / 'result'
        stage.mkdir()
        for name in references:
            target = stage / name
            target.parent.mkdir(exist_ok=True)
            copyfile(directory / name, target)
        shown, details = edge_previews(stage, views, occupied, grid, gaps, blocks, added, report)
        write_json(stage / 'edge-candidates.json', {
            'format': EDGE_REVIEW_FORMAT, 'inputs': inputs, 'visible_in_views': shown,
            'candidates': [record | {'detail': detail} for record, detail in zip(records, details)], **decisions,
        })
        # Keep the exact existing block rows, including owners and palette indices.
        palette = {material: index for index, material in enumerate(scene['palette'])}
        rows = [*scene['blocks'], *([*cell, palette[block], 'edge_repair'] for cell, block in added.items())]
        write_json(stage / 'blocks-before.json', scene)
        write_json(stage / 'blocks.json', {**scene, 'blocks': sorted(rows, key=lambda row: row[:3])})
        write_json(stage / 'mesh-review.json', {
            **report, 'before_count': len(blocks), 'after_count': len(rows),
            'correction': {'added': len(added), 'removed': 0},
            'edges': {'candidates': len(gaps), 'floor_candidates': sum(gap.floor_edge for gap in gaps),
                      'protected_open_columns': sum(len(aperture.columns) for aperture in apertures), **decisions},
        })
        stage.rename(out)
    print(f'직선 후보 {len(gaps)}곳 / 복원 {len(added)}블록 - {out}')


def load_edge_scan(path, inputs):
    saved = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(saved, dict) or saved.get('format') != EDGE_REVIEW_FORMAT:
        raise ValueError('현재 명령으로 만든 직선 검토 자료를 지정해 주세요.')
    if saved.get('inputs') != inputs:
        raise ValueError('검토 때와 블록·GLB·사진·Clay 또는 격자가 달라졌습니다. 현재 입력으로 다시 검토해 주세요.')
    return saved


def check_reviewed_candidates(scan, records, selected):
    saved = scan.get('candidates')
    if not isinstance(saved, list):
        raise ValueError('저장된 직선 후보 목록을 확인해 주세요.')
    for number in set(selected):
        if not 1 <= number <= min(len(records), len(saved)):
            raise ValueError('현재 검토 자료에 있는 직선 후보 번호를 지정해 주세요.')
        record, reviewed = records[number - 1], saved[number - 1]
        if not isinstance(reviewed, dict) or any(reviewed.get(key) != value for key, value in record.items()):
            raise ValueError(f'후보 {number}의 좌표나 검증 조건이 검토 때와 다릅니다. 다시 검토해 주세요.')


def review_references(report):
    photo = report.get('photo')
    if photo is not None:
        if photo not in {f'photo.{extension}' for extension in PHOTO_FORMATS.values()}:
            raise ValueError('원본 사진 파일명을 확인해 주세요.')
        yield Path(photo)
    for view in report['views']:
        index = view['index']
        if type(index) is not int or not 0 <= index < 8:
            raise ValueError('Clay 시점 번호가 올바르지 않습니다.')
        yield Path('clay') / f'view-{index:02d}.jpg'


def edge_previews(stage, views, occupied, grid, gaps, blocks, added, report):
    marked = occupied.copy()
    empty = np.empty((0, 3), dtype=int)
    regions = []
    for gap in gaps:
        cells = np.array(gap.cells)
        marked[tuple(cells.T)] = True
        regions.append(SurfaceRegion('edge', gap.axis, gap.side, cells, empty, empty))
    final = occupied.copy()
    colors = np.full(occupied.shape, 'white_concrete', dtype='U32')
    for cell, material in blocks.items():
        colors[cell] = material.removeprefix('minecraft:')
    highlights = colors.copy()
    for cell, material in added.items():
        final[cell] = True
        colors[cell] = material.removeprefix('minecraft:')
        highlights[cell] = 'red_concrete'
    shown = {}
    for view in views:
        yaw = clay_yaw(view)
        preview, visible = numbered_view(marked, regions, grid, yaw)
        shown[view] = visible
        before = numbered_view(occupied, [], grid, yaw, materials=colors)[0]
        panels = [('Current blocks', before), ('Candidates', preview)]
        reference = stage / 'clay' / f'view-{view:02d}.jpg'
        if reference.is_file():
            with Image.open(reference) as clay:
                panels.insert(0, ('Clay', clay.convert('RGB').resize((RESOLUTION, RESOLUTION))))
        write_panels(stage / f'edge-candidates-{view:02d}.jpg', panels)
        if added:
            centers = project(grid.world_points(np.array(list(added)) + .5), yaw)
            size = np.minimum(RESOLUTION, np.ceil(np.ptp(centers, axis=0) + [140, 90]).astype(int))
            center = (centers.min(axis=0) + centers.max(axis=0)) / 2
            start = np.clip(np.rint(center - size / 2).astype(int), 0, RESOLUTION - size)
            crop = (*map(int, start), *map(int, start + size))
            comparison = [('Before', before),
                ('Added blocks in red', numbered_view(final, [], grid, yaw, materials=highlights)[0]),
                ('After', numbered_view(final, [], grid, yaw, materials=colors)[0]),
            ]
            panels = [(caption, panel.crop(crop).resize(tuple(map(int, size * 2)), Image.Resampling.NEAREST))
                      for caption, panel in comparison]
            write_panels(stage / f'edge-comparison-{view:02d}.jpg', panels)
    details = candidate_details(stage, report, occupied, marked, grid, gaps, colors)
    return shown, details
