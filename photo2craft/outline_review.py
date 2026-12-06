"""Save a reproducible comparison against an existing GLB block conversion."""
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

import numpy as np

from .java_export import checked_blocks
from .mesh import PHOTO_FORMATS, REVIEW_FORMAT, grid_coordinates, load_geometry, voxelize
from .outline import refine_outline
from .surface_review import write_json
from .surfaces import mesh_depths


def review_outline(directory: Path, mesh: Path, out: Path):
    if out.exists():
        raise ValueError('새 윤곽 보정 결과 폴더를 지정해 주세요.')
    report = json.loads((directory / 'mesh-review.json').read_bytes())
    if not isinstance(report, dict) or report.get('format') != REVIEW_FORMAT:
        raise ValueError('GLB 변환 결과 폴더를 지정해 주세요.')
    if sha256(mesh.read_bytes()).hexdigest() != report.get('mesh_sha256'):
        raise ValueError('블록을 만든 것과 같은 GLB를 지정해 주세요.')
    foundation = directory / 'blocks-foundation.json'
    scene_path = foundation if foundation.is_file() else directory / 'blocks.json'
    source = scene_path.read_bytes()
    scene = json.loads(source)
    blocks = checked_blocks(scene)
    vertices, faces = load_geometry(mesh)
    positions, grid = grid_coordinates(vertices, report['front_yaw'], report['extent'])
    cells = np.array(list(blocks))
    if report.get('size') != grid.size.tolist() or (cells >= grid.size).any():
        raise ValueError('저장된 블록 격자가 GLB와 일치하지 않습니다.')
    occupied = np.zeros(grid.size, dtype=bool)
    occupied[tuple(cells.T)] = True
    draft = voxelize(positions, faces, grid.size)
    depths = mesh_depths(positions, faces, grid.size)
    corrected, outline = refine_outline(draft, occupied, depths, blocks)
    palette = {material: index for index, material in enumerate(scene['palette'])}
    added, removed = corrected.keys() - blocks.keys(), blocks.keys() - corrected.keys()
    rows = [row for row in scene['blocks'] if tuple(row[:3]) in corrected]
    rows.extend([*cell, palette[corrected[cell]], 'outline'] for cell in added)
    rows.sort(key=lambda row: row[:3])

    photo = report.get('photo')
    if photo is not None and photo not in {f'photo.{extension}' for extension in PHOTO_FORMATS.values()}:
        raise ValueError('원본 사진 파일명을 확인해 주세요.')
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.outline-review-', dir=out.parent) as temporary:
        stage = Path(temporary) / 'result'
        stage.mkdir()
        if photo is not None:
            copyfile(directory / photo, stage / photo)
        (stage / 'blocks-before.json').write_bytes(source)
        write_json(stage / 'blocks.json', {**scene, 'blocks': rows})
        write_json(stage / 'mesh-review.json', {
            **report, 'views': [], 'view_source': 'local_glb',
            'before_count': len(blocks), 'after_count': len(corrected),
            'correction': {'added': len(added), 'removed': len(removed)},
            'outline': {**outline, 'base_sha256': sha256(source).hexdigest()},
        })
        stage.rename(out)
    print(f'윤곽 후보 {len(outline["edges"])}곳 · {len(added)}블록 추가 · {len(removed)}블록 제거 - {out}')
