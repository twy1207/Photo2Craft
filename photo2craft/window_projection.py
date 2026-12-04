"""Rectify photograph outlines to an aligned wall and paint existing blocks."""
from collections import Counter
from dataclasses import dataclass
import json
from pathlib import Path
from shutil import copy2
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image, ImageFilter

from .analyze import read_plan
from .mesh import REVIEW_FORMAT, build_from_grid
from .orthographic import CELL_PIXELS, FACES, blocks_image
from .orthographic_review import (JOB_FORMAT, RESPONSE_FORMAT, PhotoFeatures, cell_mask, check_inputs,
                                 checked_feature_shape, coordinate_guide, hash_file, outline_view, photo_wall_mask,
                                 read_json)
from .photo_review import image_part, numbered_source, request_review_stage
from .surface_review import draft_materials, load_grid, write_json
from .wall_atlas import WallPatch, detect_walls, view_wall_labels
from .wall_registration import Pose, camera_basis, camera_space, image_polygon, overlap
from .windows import project_outline, valid_outline

PHOTO_MASK_SIZE = (288, 288)


@dataclass(frozen=True)
class WallProjection:
    wall: WallPatch
    photo_mask: np.ndarray
    photo_to_wall: np.ndarray
    nearby: np.ndarray
    support: np.ndarray
    adjustment: dict


@dataclass(frozen=True)
class RectifiedWall:
    image: Image.Image
    crop_to_photo: np.ndarray


def wall_to_photo(face, depth, shape, alignment):
    """Project the wall's normalized (column, row) coordinate into normalized photo space."""
    shape = np.asarray(shape)
    span = max(shape)
    position = np.zeros(3)
    position[face.axis] = depth + .5
    directions = np.zeros((3, 2))
    for index, (axis, reverse) in enumerate(((face.across, face.reverse_across), (face.up, face.reverse_up))):
        position[axis] = shape[axis] if reverse else 0
        directions[axis, index] = -shape[axis] if reverse else shape[axis]
    points = np.column_stack((directions, position - shape / 2)) / span
    pose = Pose(alignment['yaw'], alignment['elevation'], alignment['camera_distance'])
    outward, right, up = camera_basis(pose)
    denominator = np.array([0, 0, pose.distance]) - outward @ points
    scale = alignment['projection_scale']
    x_offset, y_offset = alignment['projection_offset_xy']
    width, height = np.asarray(alignment['analysis_size_xy']) - 1
    return np.vstack(((scale * (right @ points) + x_offset * denominator) / width,
                      (-scale * (up @ points) + y_offset * denominator) / height, denominator))


def sampled_photo_wall(wall, occupied, alignment):
    pose = Pose(alignment['yaw'], alignment['elevation'], alignment['camera_distance'])
    coords = (wall.cells + .5 - np.array(occupied.shape) / 2) / max(occupied.shape)
    screen, _, _ = camera_space(coords, pose)
    return ((screen * alignment['projection_scale'] + alignment['projection_offset_xy'])
            / (np.array(alignment['analysis_size_xy']) - 1))


def common_edge_shift(delta, limit, *, partial):
    if not (np.all(delta >= .015) or np.all(delta <= -.015)):
        return 0.
    close = np.ptp(delta) <= .025
    if not close and not partial:
        return 0.
    # For a partial wall, do not extend the shift beyond either edge's displacement.
    amount = abs(delta.mean()) if close else np.min(np.abs(delta))
    return -float(np.sign(delta[0]) * min(limit, amount))


def local_wall_adjustment(wall, points, outline, mask, photo_to_wall):
    """Compare the original camera against bounded corrections from both wall edges."""
    source = np.asarray(outline) / 1000
    observed = np.stack((source.min(axis=0), source.max(axis=0)))
    measured = np.stack((points.min(axis=0), points.max(axis=0)))
    delta = observed - measured
    horizontal, vertical = delta.T
    x_scale = 1.
    x_offset = common_edge_shift(horizontal, .085, partial=True)
    if horizontal[0] * horizontal[1] < 0 and np.ptp(observed[:, 0]) > .08:
        x_scale = float(np.clip(np.ptp(measured[:, 0]) / np.ptp(observed[:, 0]), .72, 1.25))
        x_offset = measured[:, 0].mean() - x_scale * observed[:, 0].mean()
    y_offset = common_edge_shift(vertical, .045, partial=False) if len(np.unique(source, axis=0)) == 4 else 0.

    def score(adjustment):
        projected = photo_wall_mask(wall, source, photo_to_wall @ adjustment, PHOTO_MASK_SIZE)
        return overlap(np.asarray(projected) > 0, mask)

    options = [np.eye(3)]
    if x_offset or x_scale != 1.:
        options.append(np.array([[x_scale, 0, x_offset], [0, 1, 0], [0, 0, 1]]))
    if y_offset:
        probe = options[-1].copy()
        probe[1, 2] = y_offset
        options.append(probe)
    before = score(options[0])
    after, transform = max(((score(option), option) for option in options), key=lambda candidate: candidate[0])
    if after < before + .015:
        transform, after = options[0], before
    report = {'x_scale': round(float(transform[0, 0]), 4), 'x_offset': round(float(transform[0, 2]), 4),
              'y_offset': round(float(transform[1, 2]), 4),
              'wall_overlap_before': round(before, 3), 'wall_overlap_after': round(after, 3)}
    return transform, report


def build_wall_projections(occupied, walls, alignment):
    indexed = {wall.label: wall for wall in walls}
    labelled = {}
    projections = {}
    for record in alignment['walls']:
        if record['status'] != 'linked':
            continue
        wall = indexed.get(record['wall'])
        if wall is None or record['direction'] != wall.direction:
            raise ValueError('정합 결과의 외벽 번호가 해당 GLB 격자와 일치하지 않습니다.')
        face = FACES[wall.direction]
        wall_outline = next((item['outline_xy'] for item in alignment['photo_walls_used']
                             if item['id'] == record['photo_wall']), None)
        if wall_outline is None:
            raise ValueError('정합한 사진 외벽의 윤곽이 없습니다.')
        mask = image_polygon(PHOTO_MASK_SIZE, wall_outline)
        measured = sampled_photo_wall(wall, occupied, alignment)
        try:
            inverse = np.linalg.inv(wall_to_photo(face, wall.depth, occupied.shape, alignment))
        except np.linalg.LinAlgError:
            continue
        correction, details = local_wall_adjustment(wall, measured, wall_outline, mask, inverse)
        nearby = np.asarray(Image.fromarray(wall.mask).convert('L').filter(ImageFilter.MaxFilter(7))) > 0
        if wall.direction not in labelled:
            labelled[wall.direction] = view_wall_labels(occupied, walls, wall.direction)
        coplanar = [patch.number for patch in walls if patch.direction == wall.direction and patch.depth == wall.depth]
        nearby &= np.isin(labelled[wall.direction], [0, *coplanar])
        projections[record['photo_wall']] = WallProjection(
            wall, mask, inverse @ correction, nearby, face.layer_support(occupied, wall.depth), details)
    return projections


def feature_wall(mask, projections):
    area = np.count_nonzero(mask)
    if not area:
        raise ValueError('empty_photo_outline')
    ranked = sorted(((int(np.count_nonzero(mask & projection.photo_mask)) / int(area), name)
                     for name, projection in projections.items()), reverse=True)
    if not ranked or ranked[0][0] < .83:
        raise ValueError('outside_aligned_photo_wall')
    if len(ranked) > 1 and ranked[1][0] > .20:
        raise ValueError('overlapping_photo_walls')
    return ranked[0][1]


def same_window_frame(first, second, shape):
    bounds = []
    for record in (first, second):
        outline = np.asarray(record['view_outline_xy']) * (np.asarray(shape[::-1]) / 1000)
        bounds.append((outline.min(axis=0), outline.max(axis=0)))
    (low, high), (other_low, other_high) = sorted(bounds, key=lambda pair: pair[0][0])
    gap = other_low[0] - high[0]
    width = min(high[0] - low[0], other_high[0] - other_low[0])
    return -.20 * width <= gap <= .30 and max(abs(low[1] - other_low[1]), abs(high[1] - other_high[1])) <= .45


def combine_window_panes(records, candidates, features, projections):
    labels = list(candidates)
    for i, label in enumerate(labels):
        if label not in candidates or features[label].shape != 'rectangle':
            continue
        first = records[label]
        for other in labels[i + 1:]:
            if other not in candidates or features[other].shape != 'rectangle':
                continue
            second = records[other]
            if first['photo_wall'] != second['photo_wall']:
                continue
            shape = projections[first['photo_wall']].wall.mask.shape
            if not same_window_frame(first, second, shape):
                continue
            current = set(map(tuple, candidates[label]))
            following = set(map(tuple, candidates[other]))
            if not current & following:
                continue
            candidates[label] = np.asarray(sorted(current | following), dtype=int)
            candidates.pop(other)
            points = np.asarray(first['view_outline_xy'] + second['view_outline_xy'])
            (lx, ly), (rx, ry) = (points.min(axis=0).tolist(), points.max(axis=0).tolist())
            first['view_outline_xy'] = [[lx, ly], [rx, ly], [rx, ry], [lx, ry]]
            first.setdefault('source_ids', [label]).append(other)
            second.update(status='combined', reason='same_outer_frame', combined_with=label)


def paint_projected_windows(occupied, materials, features, projections):
    colors = materials.copy()
    records, candidates = {}, {}
    protected = np.zeros(PHOTO_MASK_SIZE[::-1], dtype=bool)
    for feature in features.values():
        if feature.kind in {'door', 'opening'}:
            protected |= image_polygon(PHOTO_MASK_SIZE, feature.photo_outline_xy)
    for label, feature in features.items():
        if feature.kind != 'window':
            continue
        record = {'id': label, 'kind': 'window', 'photo_outline_xy': feature.photo_outline_xy}
        records[label] = record
        try:
            outline = valid_outline(feature.photo_outline_xy)
            photo_mask = image_polygon(PHOTO_MASK_SIZE, feature.photo_outline_xy)
            if np.count_nonzero(photo_mask & protected) > .10 * np.count_nonzero(photo_mask):
                raise ValueError('overlapping_photo_opening')
            name = feature_wall(photo_mask, projections)
            projection = projections[name]
            wall = projection.wall
            record.update(photo_wall=name, wall=wall.label, direction=wall.direction, depth=wall.depth)
            vertices = np.rint(outline * (np.asarray(PHOTO_MASK_SIZE) - 1)).astype(int)
            guard = Image.fromarray(projection.photo_mask).convert('L').filter(ImageFilter.MaxFilter(3))
            if not np.all(np.asarray(guard)[vertices[:, 1], vertices[:, 0]]):
                raise ValueError('window_crosses_photo_wall_edge')
            mapped = checked_feature_shape(feature, project_outline(outline, projection.photo_to_wall))
            record['view_outline_xy'] = np.rint(mapped * 1000).astype(int).tolist()
            mask = cell_mask(mapped, wall.mask.shape)
            supported = mask & projection.nearby & (projection.support >= 0)
            coverage = int(supported.sum()) / max(int(mask.sum()), 1)
            record['wall_coverage'] = round(coverage, 3)
            if coverage < .60:
                raise ValueError('insufficient_wall_support')
            rows, cols = np.nonzero(supported)
            face = FACES[wall.direction]
            points = face.cells(rows, cols, projection.support[rows, cols], occupied.shape)
            candidates[label] = points
        except ValueError as error:
            record.update(status='held', reason=str(error))
    combine_window_panes(records, candidates, features, projections)
    usage = Counter(tuple(cell) for points in candidates.values() for cell in points)
    for label, points in candidates.items():
        record = records[label]
        if any(usage[tuple(cell)] > 1 for cell in points):
            record.update(status='held', reason='overlapping_window_projection')
            continue
        colors[tuple(points.T)] = 'glass'
        record.update(status='applied', glass_blocks=len(points), cells=sorted(points.tolist()))
    return colors, list(records.values())


def rectified_wall(photo, projection):
    rows, cols = np.nonzero(projection.nearby)
    height, width = projection.wall.mask.shape
    crop = (int(cols.min()), int(rows.min()), int(cols.max()) + 1, int(rows.max()) + 1)
    left, top, right, bottom = crop
    to_wall = np.array([[1 / (width * CELL_PIXELS), 0, left / width],
                        [0, 1 / (height * CELL_PIXELS), top / height], [0, 0, 1]])
    to_normalized = np.linalg.inv(projection.photo_to_wall) @ to_wall
    size = ((right - left) * CELL_PIXELS, (bottom - top) * CELL_PIXELS)
    if abs(to_normalized[2, 2]) < 1e-9:
        raise ValueError('wall_crop_at_vanishing_line')
    normalized = to_normalized / to_normalized[2, 2]
    to_photo = np.diag([photo.width - 1, photo.height - 1, 1]) @ normalized
    image = photo.transform(size, Image.Transform.PERSPECTIVE, to_photo.ravel()[:8], Image.Resampling.BICUBIC,
                            fillcolor='#182430')
    to_mask = np.diag([PHOTO_MASK_SIZE[0] - 1, PHOTO_MASK_SIZE[1] - 1, 1]) @ normalized
    inside = Image.fromarray(projection.photo_mask).convert('L').transform(
        size, Image.Transform.PERSPECTIVE, to_mask.ravel()[:8], Image.Resampling.NEAREST)
    image = Image.composite(image, Image.new('RGB', size, '#182430'), inside)
    return RectifiedWall(image, normalized @ np.diag([size[0] - 1, size[1] - 1, 1]))


def read_window_features(inputs, evidence):
    saved = read_json(evidence)
    if saved.get('format') == RESPONSE_FORMAT:
        if saved.get('inputs') != inputs:
            raise ValueError('저장된 창 윤곽과 검토 초안의 입력이 일치하지 않습니다.')
    elif saved.get('photo_sha256') != inputs['photo_sha256']:
        raise ValueError('저장된 창 윤곽과 검토 초안의 사진이 일치하지 않습니다.')
    return PhotoFeatures.model_validate(saved['features']), 'replay'


def request_rectified_features(crops):
    parts = [{'text': (
        'Each image pair shows a single wall rectified from the original building photo. '
        'Look for every visible real window, door, or open passage on that wall. '
        'Use the exact supplied facade ID. Trace the complete outer frame of each feature as ordered [x,y] '
        'points from 0 to 1000 in that crop, using the grid copy only as a coordinate guide. '
        'Use kind window, door, or opening and shape rectangle, arched, triangular, or irregular. '
        'For arched and pointed windows give both jambs, the sill, both shoulders, and the arch tip as a '
        'single polygon in perimeter order. Keep every pane inside a shared frame in one feature. '
        'Omit shaded image margins, reflections, columns, roof trim, and other buildings.'
    )}]
    for name, crop in crops.items():
        parts.extend(({'text': f'facade ID: {name}. Original crop followed by coordinate guide.'},
                      image_part(crop.image), image_part(coordinate_guide(crop.image))))
    raw = read_plan(request_review_stage(parts, PhotoFeatures, '정면 보정한 사진 창 윤곽'), PhotoFeatures)
    returned, rejected = [], []
    for feature in raw.features:
        try:
            if feature.facade not in crops:
                raise ValueError('unrecognized_photo_wall')
            mapped = project_outline(valid_outline(feature.photo_outline_xy), crops[feature.facade].crop_to_photo)
            if np.any((mapped < -.015) | (mapped > 1.015)):
                raise ValueError('crop_outline_outside_photo')
            mapped = np.rint(np.clip(mapped, 0, 1) * 1000).astype(int).tolist()
            valid_outline(mapped)
        except ValueError as error:
            rejected.append({'photo_wall': feature.facade, 'reason': str(error)})
            continue
        returned.append(feature.model_copy(update={'photo_outline_xy': [tuple(point) for point in mapped]}))
    return PhotoFeatures(features=returned), rejected


def project_mesh_windows(directory: Path, alignment_path: Path, out: Path, *, evidence=None):
    out = out.resolve()
    job = read_json(directory / 'review.json')
    if job.get('format') != JOB_FORMAT:
        raise ValueError('6방향 검토 초안을 지정해 주세요.')
    if out.exists():
        raise ValueError('새 창 배치 결과 폴더를 지정해 주세요.')
    inputs = job['inputs']
    check_inputs(directory, inputs)
    alignment = read_json(alignment_path)
    if alignment.get('inputs') != inputs:
        raise ValueError('같은 검토 초안에서 align-mesh-photo로 만든 외벽 정합 결과를 지정해 주세요.')
    mesh = directory / 'model.glb'
    _, _, grid, occupied, depths, _ = load_grid(mesh, inputs['extent'], inputs['front_yaw'])
    atlas = detect_walls(occupied, depths)
    projections = build_wall_projections(occupied, atlas, alignment)
    photo = directory / 'photo.jpg'
    crops = {}
    with Image.open(photo) as opened:
        source = opened.convert('RGB')
        for name, projection in projections.items():
            try:
                crops[name] = rectified_wall(source, projection)
            except ValueError:
                continue
    rejected = []
    pending = None
    if evidence is not None:
        features, origin = read_window_features(inputs, evidence)
    elif crops:
        out.parent.mkdir(parents=True, exist_ok=True)
        pending = out.with_name(f'{out.name}-pending-photo-features.json')
        alignment_hash = hash_file(alignment_path)
        if pending.is_file():
            saved = read_json(pending)
            if saved.get('alignment_sha256') != alignment_hash:
                raise ValueError('이 결과 폴더에 다른 정합의 창 윤곽이 저장되어 있습니다. 새 결과 폴더를 지정해 주세요.')
            features, _ = read_window_features(inputs, pending)
            rejected = saved['rejected_photo_outlines']
            origin = 'rectified_photo_cache'
        else:
            features, rejected = request_rectified_features(crops)
            payload = {'photo_sha256': inputs['photo_sha256'], 'alignment_sha256': alignment_hash,
                       'features': features.model_dump(mode='json'), 'rejected_photo_outlines': rejected}
            with pending.open('x', encoding='utf-8') as stream:
                json.dump(payload, stream, ensure_ascii=False)
                stream.write('\n')
            origin = 'rectified_photo_api'
    else:
        raise ValueError('창 윤곽을 인식할 정면 보정 외벽이 없습니다.')
    labelled = {f'F{index}': entry for index, entry in enumerate(features.features, 1)}
    texture = draft_materials(mesh, grid)
    materials = texture if texture is not None else np.full(occupied.shape, 'white_concrete', dtype='<U19')
    colors, records = paint_projected_windows(occupied, materials, labelled, projections)
    before, after = build_from_grid(occupied, materials), build_from_grid(occupied, colors)
    applied = [record for record in records if record['status'] == 'applied']

    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.window-project-', dir=out.parent) as temporary:
        stage = Path(temporary) / 'result'
        orthographic = stage / 'orthographic'
        crop_directory = stage / 'rectified-walls'
        orthographic.mkdir(parents=True)
        crop_directory.mkdir()
        copy2(photo, stage / 'photo.jpg')
        numbered_source(photo, {key: item for key, item in labelled.items() if item.kind == 'window'}).save(
            stage / 'photo-features.jpg', quality=94)
        for name, crop in crops.items():
            crop.image.save(crop_directory / f'{name}.png')
        for direction, face in FACES.items():
            blocks_image(occupied, materials, face).save(orthographic / f'{direction}-before.png')
            drawn = blocks_image(occupied, colors, face)
            for record in records:
                if record.get('direction') == direction and 'view_outline_xy' in record and record['status'] != 'combined':
                    color = '#8fead3' if record['status'] == 'applied' else '#f3b56c'
                    outline_view(drawn, record['view_outline_xy'], record['id'], color)
            drawn.save(orthographic / f'{direction}-blocks.png')
        write_json(stage / 'blocks-before.json', before.as_dict())
        write_json(stage / 'blocks.json', after.as_dict())
        write_json(stage / 'photo-features.json', {'photo_sha256': inputs['photo_sha256'],
                                                  'features': features.model_dump(mode='json')})
        write_json(stage / 'mesh-review.json', {
            'format': REVIEW_FORMAT, 'photo': 'photo.jpg', 'size': grid.size.tolist(),
            'extent': inputs['extent'], 'front_yaw': inputs['front_yaw'], 'mesh_sha256': inputs['mesh_sha256'],
            'views': [], 'orthographic_views': list(FACES), 'feature_source': origin,
            'texture_sampled': texture is not None, 'before_count': len(before.blocks), 'after_count': len(after.blocks),
            'correction': {'added': 0, 'removed': 0}, 'features': records, 'rejected_photo_outlines': rejected,
            'windows': {'applied': applied, 'skipped': [record for record in records if record['status'] == 'held']},
            'wall_adjustments': {name: {'wall': projection.wall.label, **projection.adjustment}
                                 for name, projection in projections.items()},
        })
        stage.rename(out)
    if pending is not None:
        try:
            pending.unlink(missing_ok=True)
        except OSError:
            print(f'재실행용 사진 응답도 저장되었습니다 - {pending}')
    window_count = sum(record['status'] != 'combined' for record in records)
    print(f'창문 {len(applied)}/{window_count}개 적용 · 유리 {int(np.count_nonzero(colors != materials))}블록 - {out}')
