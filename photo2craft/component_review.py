"""Inspect disconnected blocks against the GLB that produced them."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

import numpy as np

from .java_export import checked_blocks
from .mesh import PHOTO_FORMATS, REVIEW_FORMAT, grid_coordinates, load_geometry, triangle_hits
from .outline import projection_matches
from .surface_review import write_json
from .surfaces import exposed_levels, mesh_depths
from .topology import components


def glb_face_groups(vertices, faces):
    from trimesh import Trimesh

    mesh = Trimesh(vertices=vertices, faces=faces, process=False)
    mesh.merge_vertices()
    parents = list(range(len(faces)))

    def root(face):
        while parents[face] != face:
            parents[face] = parents[parents[face]]
            face = parents[face]
        return face

    for first, second in mesh.face_adjacency.tolist():
        parents[root(first)] = root(second)
    _, groups, sizes = np.unique([root(face) for face in range(len(faces))],
                                  return_inverse=True, return_counts=True)
    return groups, sizes


def component_evidence(occupied, parts, materials, vertices, faces, depths):
    main = np.zeros_like(occupied)
    main[tuple(np.array(sorted(parts[0])).T)] = True
    seen = np.zeros_like(occupied)
    boundaries = []
    for axis in range(3):
        pair = []
        for side in (0, 1):
            levels = exposed_levels(occupied, axis, side)
            visible = np.nonzero(levels >= 0)
            np.moveaxis(seen, axis, -1)[(*visible, levels[visible])] = True
            pair.append(exposed_levels(main, axis, side))
        boundaries.append(pair)

    coordinates = [np.array(sorted(part)) for part in parts[1:]]
    labels = np.zeros(occupied.shape, dtype=int)
    for index, cells in enumerate(coordinates, 1):
        labels[tuple(cells.T)] = index
    evidence = [set() for _ in parts]
    groups, sizes = glb_face_groups(vertices, faces)
    largest = sizes.max()
    for cells, face_ids in triangle_hits(vertices, faces, np.asarray(occupied.shape)):
        hit_labels = labels[tuple(cells.T)]
        detached = hit_labels > 0
        for label, group in zip(hit_labels[detached], groups[face_ids[detached]]):
            evidence[label].add(group)

    records = []
    for index, cells in enumerate(coordinates, 1):
        enclosed = np.ones(len(cells), dtype=bool)
        for axis, (near, far) in enumerate(boundaries):
            lateral = tuple(np.delete(cells, axis, axis=1).T)
            enclosed &= (near[lateral] >= 0) & (near[lateral] < cells[:, axis]) & (cells[:, axis] < far[lateral])
        coords = tuple(cells.T)
        without = occupied.copy()
        without[coords] = False
        source_groups = sorted((int(sizes[group]) for group in evidence[index]), reverse=True)
        records.append({
            'id': index, 'cells': cells.tolist(), 'size': len(cells),
            'bounds': [cells.min(axis=0).tolist(), cells.max(axis=0).tolist()],
            'materials': dict(Counter(materials[tuple(cell)] for cell in cells.tolist())),
            'enclosed_cells': int(enclosed.sum()), 'visible_cells': int(seen[coords].sum()),
            'supporting_glb_face_groups': source_groups,
            'touches_largest_glb_group': any(sizes[group] == largest for group in evidence[index]),
            'keeps_glb_silhouette': projection_matches(occupied, without, depths),
        })
    return records


def select_components(occupied, records, selected, depths):
    current = occupied.copy()
    removed, held = [], []
    for index in sorted(set(selected)):
        if not 1 <= index <= len(records):
            raise ValueError('검토 자료에 있는 조각 번호를 지정해 주세요.')
        record = records[index - 1]
        if 'minecraft:glass' in record['materials'] or record['touches_largest_glb_group']:
            held.append({'id': index, 'reason': 'protected_structure'})
            continue
        candidate = current.copy()
        candidate[tuple(np.array(record['cells']).T)] = False
        if not projection_matches(current, candidate, depths):
            held.append({'id': index, 'reason': 'glb_silhouette'})
            continue
        removed.append(index)
        current = candidate
    return current, removed, held


def review_components(directory: Path, mesh: Path, out: Path, *, selected=(), scan_path=None):
    if out.exists():
        raise ValueError('새 분리 조각 검토 결과 폴더를 지정해 주세요.')
    if selected and scan_path is None:
        raise ValueError('--select와 함께 검토한 component-scan.json을 --from-scan에 지정해 주세요.')
    report = json.loads((directory / 'mesh-review.json').read_bytes())
    if not isinstance(report, dict) or report.get('format') != REVIEW_FORMAT:
        raise ValueError('GLB 변환 결과 폴더를 지정해 주세요.')
    mesh_digest = sha256(mesh.read_bytes()).hexdigest()
    if mesh_digest != report.get('mesh_sha256'):
        raise ValueError('블록을 만든 것과 같은 GLB를 지정해 주세요.')
    source = (directory / 'blocks.json').read_bytes()
    scene = json.loads(source)
    materials = checked_blocks(scene)
    vertices, faces = load_geometry(mesh)
    positions, grid = grid_coordinates(vertices, report['front_yaw'], report['extent'])
    cells = np.array(list(materials))
    if report.get('size') != grid.size.tolist() or (cells >= grid.size).any():
        raise ValueError('저장된 블록 격자가 GLB와 일치하지 않습니다.')
    occupied = np.zeros(grid.size, dtype=bool)
    occupied[tuple(cells.T)] = True
    depths = mesh_depths(positions, faces, grid.size)
    parts = sorted(components(occupied), key=lambda part: (-len(part), min(part)))
    records = component_evidence(occupied, parts, materials, positions, faces, depths) if len(parts) > 1 else []
    inputs = {'mesh_sha256': mesh_digest, 'blocks_sha256': sha256(source).hexdigest(), 'size': report['size'],
              'extent': report['extent'], 'front_yaw': report['front_yaw']}
    scan = {'format': 'photo2craft-component-scan-v1', 'inputs': inputs, 'main_blocks': len(parts[0]),
            'components': records}
    if scan_path is not None:
        previous = json.loads(scan_path.read_bytes())
        if not isinstance(previous, dict) or any(previous.get(key) != value for key, value in scan.items()):
            raise ValueError('같은 GLB와 블록 변환본으로 만든 분리 조각 검토 자료를 지정해 주세요.')
    final, removed, held = select_components(occupied, records, selected, depths)
    rows = [row for row in scene['blocks'] if final[tuple(row[:3])]]
    photo = report.get('photo')
    if photo is not None and photo not in {f'photo.{extension}' for extension in PHOTO_FORMATS.values()}:
        raise ValueError('원본 사진 파일명을 확인해 주세요.')
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.component-review-', dir=out.parent) as temporary:
        stage = Path(temporary) / 'result'
        stage.mkdir()
        if photo is not None:
            copyfile(directory / photo, stage / photo)
        (stage / 'blocks-before.json').write_bytes(source)
        write_json(stage / 'blocks.json', {**scene, 'blocks': rows})
        write_json(stage / 'component-scan.json', {**scan, 'removed': removed, 'held': held})
        write_json(stage / 'mesh-review.json', {
            **report, 'views': [], 'view_source': 'local_glb',
            'before_count': len(materials), 'after_count': len(rows),
            'correction': {'added': 0, 'removed': len(materials) - len(rows)},
            'component_review': {'candidates': len(records), 'removed': removed, 'held': held},
        })
        stage.rename(out)
    print(f'분리 조각 {len(records)}개 검토 · {len(removed)}개 정리 · {len(materials) - len(rows)}블록 제거 - {out}')
