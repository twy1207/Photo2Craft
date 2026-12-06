"""Level the observed foundation of an aligned photo and block model."""
from collections import Counter
from pathlib import Path
from shutil import copy2
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .feature_review import protect_through_air, through_apertures
from .java_export import checked_blocks
from .mesh import REVIEW_FORMAT, build_from_grid
from .orthographic import FACES, blocks_image
from .orthographic_review import JOB_FORMAT, check_inputs, hash_file, read_json
from .surface_review import draft_materials, load_grid, write_json
from .surfaces import exposed_levels
from .textures import MATERIAL_DTYPE
from .topology import components
from .wall_atlas import detect_walls
from .wall_registration import Pose, camera_space, image_polygon, load_photo_structure
from .window_projection import read_window_features, wall_to_photo
from .windows import project_outline

PHOTO_SIZE = (224, 224)
MAX_FOOTING_STEP = 3
LEVEL_COLORS = ('#e7a26b', '#df8b8b', '#b4a5dd', '#7de2be', '#73afce', '#8c99de', '#bd9abc', '#c5b771')


def structural_footprint(occupied):
    """Use the main structure in the upper projections to exclude low foreground."""
    upper = occupied[:, max(1, round(occupied.shape[1] * .4)):, :].any(axis=1)
    footprint = np.zeros_like(upper)
    main = max(components(upper[:, None, :]), key=len, default=set())
    if main:
        x, _, z = np.asarray(sorted(main)).T
        footprint[x, z] = True
    return footprint


def candidate_level(bottom, footprint, height):
    cap = max(4, round(height * .18))
    levels = bottom[footprint & (bottom >= 0) & (bottom <= cap)]
    votes = Counter(levels.tolist())
    if not votes or max(votes.values()) < 8:
        return None, dict(sorted(votes.items()))
    # A low protrusion does not establish the level unless it rivals the broad contact band.
    minimum = max(8, .45 * max(votes.values()))
    target = min(level for level, count in votes.items() if count >= minimum)
    return target, dict(sorted(votes.items()))


def wall_ground_observations(occupied, walls, alignment):
    indexed = {wall.label: wall for wall in walls}
    outlines = {item['id']: item['outline_xy'] for item in alignment['photo_walls_used']}
    observations = []
    height = occupied.shape[1]
    for match in alignment['walls']:
        if match['status'] != 'linked' or match['wall'] not in indexed:
            continue
        wall = indexed[match['wall']]
        face = FACES[wall.direction]
        outline = np.asarray(outlines[match['photo_wall']]) / 1000
        following = np.roll(outline, -1, axis=0)
        delta = np.abs(following - outline)
        edges = (delta[:, 0] >= .06) & (delta[:, 1] <= .6 * delta[:, 0])
        if not edges.any():
            continue
        lower = np.where(edges, (outline[:, 1] + following[:, 1]) / 2, -1)
        i = int(lower.argmax())
        endpoints = np.array([outline[i], following[i]])
        try:
            transform = np.linalg.inv(wall_to_photo(face, wall.depth, occupied.shape, alignment))
            local = project_outline(endpoints, transform)
        except (np.linalg.LinAlgError, ValueError):
            continue
        heights = (1 - local[:, 1]) * height
        if np.ptp(heights) <= max(2.5, height * .09):
            observations.append({'photo_wall': match['photo_wall'], 'wall': wall.label,
                                 'ground_y': round(float(heights.mean()), 2),
                                 'photo_edge_xy': np.rint(endpoints * 1000).astype(int).tolist()})
    return observations


def photo_membership(cells, shape, alignment, mask):
    if not len(cells):
        return np.zeros(0, dtype=bool), np.zeros(0, dtype=bool)
    pose = Pose(alignment['yaw'], alignment['elevation'], alignment['camera_distance'])
    points = (cells + .5 - np.array(shape) / 2) / max(shape)
    photo, _, _ = camera_space(points, pose)
    photo = ((photo * alignment['projection_scale'] + alignment['projection_offset_xy'])
             / (np.asarray(alignment['analysis_size_xy']) - 1))
    limits = np.asarray(mask.shape[::-1]) - 1
    pixels = np.rint(photo * limits).astype(int)
    visible = ((pixels >= 0) & (pixels <= limits)).all(axis=1)
    found = np.zeros(len(pixels), dtype=bool)
    x, y = pixels[visible].T
    found[visible] = mask[y, x]
    return visible, found


def photo_foreground(occupied, footprint, target, alignment, structure):
    """Recognize low foreground only where the camera places it outside the building."""
    border = np.asarray(Image.fromarray(footprint).convert('L').filter(ImageFilter.MaxFilter(3))) > 0
    bottom, top = (exposed_levels(occupied, 1, side) for side in (0, 1))
    low = ~border & (bottom >= 0) & (bottom < target) & (top <= target + MAX_FOOTING_STEP + 1)
    x, z = np.nonzero(low)
    cells = np.column_stack((x, top[x, z], z))
    silhouette = image_polygon(PHOTO_SIZE, structure.building_outline_xy).copy()
    for wall in alignment['photo_walls_used']:
        silhouette |= image_polygon(PHOTO_SIZE, wall['outline_xy'])
    buffer = np.asarray(Image.fromarray(silhouette).convert('L').filter(ImageFilter.MaxFilter(9))) > 0
    visible, building = photo_membership(cells, occupied.shape, alignment, buffer)
    confirmed = np.zeros_like(footprint)
    confirmed[x[visible & ~building], z[visible & ~building]] = True
    return confirmed


def photo_floor_protection(occupied, alignment, features, target):
    passages = np.zeros(PHOTO_SIZE[::-1], dtype=bool)
    steps = np.zeros_like(passages)
    for feature in features:
        if feature.kind in {'door', 'opening'}:
            passages |= image_polygon(PHOTO_SIZE, feature.photo_outline_xy)
        elif feature.kind == 'step':
            steps |= image_polygon(PHOTO_SIZE, feature.photo_outline_xy)
    protected = np.zeros_like(occupied)
    if not passages.any() and not steps.any():
        return protected
    cells = np.indices((occupied.shape[0], min(occupied.shape[1], target + MAX_FOOTING_STEP + 2),
                        occupied.shape[2])).reshape(3, -1).T
    if steps.any():
        expanded = np.asarray(Image.fromarray(steps).convert('L').filter(ImageFilter.MaxFilter(7))) > 0
        _, found = photo_membership(cells, occupied.shape, alignment, expanded)
        protected[tuple(cells[found].T)] = True
    if passages.any():
        expanded = np.asarray(Image.fromarray(passages).convert('L').filter(ImageFilter.MaxFilter(7))) > 0
        air = cells[(cells[:, 1] > target) & ~occupied[tuple(cells.T)]]
        _, found = photo_membership(air, occupied.shape, alignment, expanded)
        protected[tuple(air[found].T)] = True
    return protected


def retains_structure_connections(before, after, first_upper):
    if not np.array_equal(before[:, first_upper:, :], after[:, first_upper:, :]):
        return False
    labels = {cell: index for index, part in enumerate(components(after)) for cell in part if cell[1] >= first_upper}
    return all(len({labels[cell] for cell in part if cell[1] >= first_upper}) <= 1 for part in components(before))


def level_foundation_volume(occupied, footprint, target, foreground, protected):
    layers = np.arange(occupied.shape[1])[None, :, None]
    bottom = exposed_levels(occupied, 1, 0)
    above = exposed_levels(occupied & (layers >= target), 1, 0)
    nearby = (bottom >= max(0, target - MAX_FOOTING_STEP)) & (bottom <= target + MAX_FOOTING_STEP)
    columns = footprint & nearby & (above >= target) & (above <= target + MAX_FOOTING_STEP)
    band = (layers >= target) & (layers < above[:, None, :])
    trim = occupied & (layers < target)
    safe = columns & ~((band | trim) & protected).any(axis=1)
    terrain = foreground & ~(occupied & protected).any(axis=1)
    result = (occupied & ~(terrain[:, None, :] | (safe[:, None, :] & trim))) | (band & safe[:, None, :])
    return result, safe, terrain, int(np.count_nonzero(columns & ~safe))


def foundation_map(occupied, selected, target):
    levels = exposed_levels(occupied, 1, 0).T
    image = Image.new('RGB', (occupied.shape[0] * 8, occupied.shape[2] * 8), '#182430')
    draw = ImageDraw.Draw(image)
    for z, x in np.argwhere(levels >= 0):
        height = int(levels[z, x])
        color = LEVEL_COLORS[height % len(LEVEL_COLORS)] if selected[x, z] else '#425468'
        square = (int(x * 8), int(z * 8), int(x * 8 + 7), int(z * 8 + 7))
        draw.rectangle(square, fill='#73e2b3' if selected[x, z] and height == target else color)
    return image


def ground_materials(directory, block_result, occupied, grid, alignment_inputs):
    if block_result is None:
        materials = draft_materials(directory / 'model.glb', grid)
        if materials is None:
            materials = np.full(occupied.shape, 'white_concrete', dtype=MATERIAL_DTYPE)
        return materials, [], {}
    source = read_json(block_result / 'mesh-review.json')
    if (any(source.get(key) != alignment_inputs[key] for key in ('mesh_sha256', 'extent', 'front_yaw'))
            or hash_file(block_result / 'photo.jpg') != alignment_inputs['photo_sha256']):
        raise ValueError('블록 결과와 검토 초안의 사진·GLB·격자가 일치하지 않습니다.')
    saved = checked_blocks(read_json(block_result / 'blocks.json'))
    if len(saved) != int(occupied.sum()) or any(any(c >= n for c, n in zip(point, occupied.shape))
                                                or not occupied[point] for point in saved):
        raise ValueError('원래 격자의 블록을 유지한 창 보정 결과를 지정해 주세요.')
    materials = np.full(occupied.shape, 'white_concrete', dtype=MATERIAL_DTYPE)
    for point, material in saved.items():
        materials[point] = material.removeprefix('minecraft:')
    features_file = block_result / 'photo-features.json'
    features = read_window_features(alignment_inputs, features_file)[0].features if features_file.is_file() else []
    return materials, features, source


def level_mesh_foundation(directory: Path, alignment_path: Path, out: Path, *, block_result=None, evidence=None):
    out = out.resolve()
    job = read_json(directory / 'review.json')
    if job.get('format') != JOB_FORMAT:
        raise ValueError('6방향 검토 초안을 지정해 주세요.')
    if out.exists():
        raise ValueError('새 기단 보정 결과 폴더를 지정해 주세요.')
    inputs = job['inputs']
    check_inputs(directory, inputs)
    alignment = read_json(alignment_path)
    if alignment.get('inputs') != inputs:
        raise ValueError('같은 검토 초안의 wall-alignment.json을 지정해 주세요.')
    photo = directory / 'photo.jpg'
    structure, _ = load_photo_structure(alignment_path.with_name('photo-evidence.json'), photo, inputs['photo_sha256'])
    _, _, grid, original, depths, _ = load_grid(directory / 'model.glb', inputs['extent'], inputs['front_yaw'])
    atlas = detect_walls(original, depths)
    materials, features, earlier = ground_materials(directory, block_result, original, grid, inputs)
    if evidence is not None:
        features = [*features, *read_window_features(inputs, evidence)[0].features]
    body = structural_footprint(original)
    bottom = exposed_levels(original, 1, 0)
    target, votes = candidate_level(bottom, body, original.shape[1])
    observations = wall_ground_observations(original, atlas, alignment)
    for observation in observations:
        observation['supports_target'] = (target is not None and
                                          abs(observation['ground_y'] - target) <= max(2.7, .075 * original.shape[1]))
    footing = {'status': 'held', 'target_y': target, 'contact_votes': votes, 'photo_ground_edges': observations}
    revised, filled = original, materials.copy()
    selected = terrain = np.zeros_like(body)
    if target is None:
        footing['reason'] = 'insufficient_ground_band'
    elif not any(edge['supports_target'] for edge in observations):
        footing['reason'] = 'photo_ground_not_matched'
    else:
        guard = photo_floor_protection(original, alignment, features, target) | (materials == 'glass')
        protect_through_air(guard, through_apertures(original, depths))
        foreground = photo_foreground(original, body, target, alignment, structure)
        candidate, selected, terrain, protected_columns = level_foundation_volume(original, body, target, foreground, guard)
        if not selected.any() or not retains_structure_connections(original, candidate, target + MAX_FOOTING_STEP + 1):
            footing['reason'] = 'no_safe_foundation' if not selected.any() else 'structure_connection_changed'
            selected = terrain = np.zeros_like(body)
        else:
            revised = candidate
            layers = np.arange(original.shape[1])[None, :, None]
            contacts = exposed_levels(original & (layers >= target), 1, 0)
            x, y, z = np.nonzero(revised & ~original)
            fill_materials = materials[x, contacts[x, z], z]
            filled[x, y, z] = np.where(fill_materials == 'glass', 'light_gray_concrete', fill_materials)
            footing.update(status='applied', protected_columns=protected_columns)
    lower = exposed_levels(revised, 1, 0)
    added, removed = int(np.count_nonzero(revised & ~original)), int(np.count_nonzero(original & ~revised))
    footing.update(columns=int(selected.sum()), before_heights=dict(sorted(Counter(bottom[selected].tolist()).items())),
                   after_heights=dict(sorted(Counter(lower[selected].tolist()).items())),
                   foreground_columns=int(terrain.sum()), added=added, removed=removed,
                   lower_unreviewed_columns=int(np.count_nonzero((lower >= 0) & (lower < target))) if target is not None else 0)
    before, after = build_from_grid(original, materials), build_from_grid(revised, filled)

    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.photo-foundation-', dir=out.parent) as temporary:
        stage = Path(temporary) / 'result'
        views = stage / 'orthographic'
        views.mkdir(parents=True)
        copy2(photo, stage / 'photo.jpg')
        for name, face in FACES.items():
            blocks_image(original, materials, face).save(views / f'{name}-before.png')
            blocks_image(revised, filled, face).save(views / f'{name}-blocks.png')
        foundation_map(original, selected, target).save(stage / 'foundation-before.png')
        foundation_map(revised, selected, target).save(stage / 'foundation-after.png')
        write_json(stage / 'blocks-before.json', before.as_dict())
        write_json(stage / 'blocks.json', after.as_dict())
        write_json(stage / 'mesh-review.json', {**earlier, 'format': REVIEW_FORMAT, 'photo': 'photo.jpg',
                                               'extent': inputs['extent'], 'front_yaw': inputs['front_yaw'],
                                               'mesh_sha256': inputs['mesh_sha256'], 'size': grid.size.tolist(),
                                               'views': [], 'orthographic_views': list(FACES),
                                               'before_count': len(before.blocks), 'after_count': len(after.blocks),
                                               'correction': {'added': added, 'removed': removed},
                                               'foundation_correction': footing})
        stage.rename(out)
    print(f'기단 {footing["columns"]}열 · 채움 {added}블록 · 정리 {removed}블록 - {out}')
