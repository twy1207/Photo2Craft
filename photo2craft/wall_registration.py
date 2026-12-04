"""Match photo-only outlines to the labelled GLB from a common camera."""
from dataclasses import dataclass
from itertools import combinations
from math import cos, radians, sin
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from PIL import Image, ImageDraw, ImageFilter
from pydantic import Field, model_validator

from .analyze import read_plan
from .model import Identifier, Model
from .orthographic import FACES
from .orthographic_review import JOB_FORMAT, check_inputs, coordinate_guide, read_json
from .photo_review import image_part, request_review_stage
from .photo_wall_edges import edge_image, wall_cuts
from .surface_review import load_grid, write_json
from .wall_atlas import detect_walls, label_point, shared_edge_candidates, tint_mask, wall_tag
from .windows import Point

EVIDENCE_FORMAT = 'photo2craft-photo-alignment-v1'
Polygon = Annotated[list[Point], Field(min_length=3, max_length=32)]
RESOLUTION = 112
MIN_SILHOUETTE = .58
MIN_WALL_OVERLAP = .22
MIN_WALL_MARGIN = .035
MIN_SPLIT_EDGE_AGREEMENT = .55
MAX_SPLIT_SILHOUETTE_LOSS = .04
MAX_ORIENTATION_FIT_GAP = .05
MIN_VALIDATION_GAIN = .045


class PhotoWall(Model):
    id: Identifier
    outline_xy: Polygon


class PhotoStructure(Model):
    building_outline_xy: Polygon
    walls: Annotated[list[PhotoWall], Field(min_length=1, max_length=8)]

    @model_validator(mode='after')
    def unique_wall_ids(self):
        if len({wall.id for wall in self.walls}) != len(self.walls):
            raise ValueError('사진 외벽 번호가 중복됩니다.')
        return self


@dataclass(frozen=True)
class Pose:
    yaw: int
    elevation: int
    distance: float


@dataclass
class Projection:
    pose: Pose
    projection_scale: float
    offset: np.ndarray
    silhouette: np.ndarray
    wall_masks: dict
    silhouette_overlap: float
    wall_scores: np.ndarray
    assignment: dict
    edge_scores: dict
    corner_score: float
    score: float


def image_polygon(size, outline):
    image = Image.new('1', size)
    points = np.rint(np.asarray(outline) / 1000 * (np.asarray(size) - 1)).astype(int)
    ImageDraw.Draw(image).polygon([tuple(point) for point in points], fill=1)
    return np.asarray(image)


def overlap(first, second):
    shared = np.count_nonzero(first & second)
    total = np.count_nonzero(first | second)
    return shared / total if total else 0.


def camera_basis(pose):
    yaw, elevation = radians(pose.yaw), radians(pose.elevation)
    outward = np.array([sin(yaw) * cos(elevation), sin(elevation), cos(yaw) * cos(elevation)])
    right = np.array([-cos(yaw), 0, sin(yaw)])
    return outward, right, np.cross(right, outward)


def camera_space(points, pose):
    outward, right, up = camera_basis(pose)
    depth = np.sum(points * outward, axis=1)
    screen = np.column_stack((np.sum(points * right, axis=1), -np.sum(points * up, axis=1)))
    return screen / (pose.distance - depth[:, None]), depth, outward


def splat_pixels(shape, rows, columns):
    mask = np.zeros(shape, dtype=bool)
    mask[rows, columns] = True
    image = Image.fromarray(mask).convert('L').filter(ImageFilter.MaxFilter(3))
    return np.asarray(image) > 0


def pair_walls(scores):
    possible = sorted(np.ndindex(scores.shape), key=lambda item: (-scores[item], item))
    assigned, used = {}, set()
    for row, column in possible:
        if scores[row, column] <= 0:
            break
        if row not in assigned and column not in used:
            assigned[row] = column
            used.add(column)
    return assigned


def vertical_segments(polygon):
    for first, second in zip(polygon, np.roll(polygon, -1, axis=0)):
        segment = np.array(sorted((first, second), key=lambda point: point[1]))
        dx, dy = segment[1] - segment[0]
        if dy >= max(5., abs(dx) * 2.7):
            yield segment


def shared_photo_edges(structure, size):
    scale = (np.asarray(size) - 1) / 1000
    polygons = [np.asarray(wall.outline_xy) * scale for wall in structure.walls]
    segments = [list(vertical_segments(polygon)) for polygon in polygons]
    corners = {}
    for i, j in combinations(range(len(segments)), 2):
        best_length = 0.
        for first in segments[i]:
            for second in segments[j]:
                top = max(first[0, 1], second[0, 1])
                bottom = min(first[1, 1], second[1, 1])
                if bottom - top < max(7., best_length, .30 * min(np.ptp(first[:, 1]), np.ptp(second[:, 1]))):
                    continue
                x1 = np.interp((top, bottom), first[:, 1], first[:, 0])
                x2 = np.interp((top, bottom), second[:, 1], second[:, 0])
                if np.max(np.abs(x1 - x2)) > .025 * size[0]:
                    continue
                center = (x1 + x2) / 2
                centers = [polygons[index][:, 0].mean() - center.mean() for index in (i, j)]
                if centers[0] * centers[1] >= 0:
                    continue
                best_length = bottom - top
                corners[i, j] = np.column_stack((center, (top, bottom)))
    return corners


def edge_consistency(photo, projected, width):
    projected = projected[np.argsort(projected[:, 1])]
    top = max(photo[0, 1], projected[0, 1])
    bottom = min(photo[1, 1], projected[1, 1])
    if bottom - top < 4:
        return 0.
    sample = np.array([top, (top + bottom) / 2, bottom])
    difference = np.abs(np.interp(sample, photo[:, 1], photo[:, 0])
                        - np.interp(sample, projected[:, 1], projected[:, 0]))
    return max(0., 1 - float(difference.mean()) / (.045 * width))


def evaluate_pose(points, walls, wall_points, photo_mask, photo_walls, box, pose, photo_edges, mesh_edges):
    screen, depths, outward = camera_space(points, pose)
    minimum, maximum = screen.min(axis=0), screen.max(axis=0)
    span = np.maximum(maximum - minimum, 1e-8)
    low, high = box
    scale = np.dot(span, high - low) / np.dot(span, span)
    offset = (low + high - (minimum + maximum) * scale) / 2
    pixels = np.rint(screen * scale + offset).astype(int)
    x, y = pixels.T
    height, width = photo_mask.shape
    on_image = (0 <= x) & (x < width) & (0 <= y) & (y < height)
    silhouette = splat_pixels(photo_mask.shape, y[on_image], x[on_image])
    silhouette_score = overlap(silhouette, photo_mask)
    scores = np.zeros((len(photo_walls), len(walls)))
    if silhouette_score < .45:
        weight = .62 if photo_edges else .70
        return Projection(pose, float(scale), offset, silhouette, {}, silhouette_score, scores, {}, {},
                          0., weight * silhouette_score)

    front = np.full(photo_mask.shape, -np.inf)
    np.maximum.at(front, (y[on_image], x[on_image]), depths[on_image])
    front = sliding_window_view(np.pad(front, 1, constant_values=-np.inf), (3, 3)).max(axis=(2, 3))
    visible = on_image.copy()
    visible[on_image] = depths[on_image] >= front[y[on_image], x[on_image]] - .04
    masks = {}
    for i, (wall, indices) in enumerate(zip(walls, wall_points)):
        face = FACES[wall.direction]
        if outward[face.axis] * (1 if face.high else -1) <= .13:
            continue
        shown = indices[visible[indices]]
        if len(shown) < max(4, .15 * len(indices)):
            continue
        mask = splat_pixels(photo_mask.shape, y[shown], x[shown])
        masks[i] = mask
        scores[:, i] = [overlap(mask, observed) for observed in photo_walls]
    assignment = pair_walls(scores)
    wall_score = sum(scores[row, column] for row, column in assignment.items()) / len(photo_walls)
    corners = {}
    for (i, j), observed in photo_edges.items():
        pair = tuple(sorted((assignment[i], assignment[j]))) if i in assignment and j in assignment else None
        edge = mesh_edges.get(pair)
        if edge is None:
            corners[i, j] = 0.
            continue
        projected, _, _ = camera_space(edge, pose)
        corners[i, j] = edge_consistency(observed, projected * scale + offset, width)
    corner_score = sum(corners.values()) / len(corners) if corners else 0.
    score = (.62 * silhouette_score + .28 * wall_score + .10 * corner_score if corners
             else .70 * silhouette_score + .30 * wall_score)
    selected_masks = {index: masks[index] for index in assignment.values()}
    return Projection(pose, float(scale), offset, silhouette, selected_masks, silhouette_score, scores, assignment,
                      corners, corner_score, score)


def search_registration(occupied, walls, size, structure, *, poses=None):
    scale = RESOLUTION / max(size)
    search_size = tuple(max(2, round(dimension * scale)) for dimension in size)
    photo_mask = image_polygon(search_size, structure.building_outline_xy)
    photo_walls = [image_polygon(search_size, wall.outline_xy) for wall in structure.walls]
    locations = np.argwhere(photo_mask)
    if len(locations) < 16 or min(np.ptp(locations, axis=0)) < 6:
        raise ValueError('사진에서 건물 외곽을 확인할 수 없습니다.')
    if any(np.count_nonzero(wall & photo_mask) < 8 for wall in photo_walls):
        raise ValueError('사진 외벽 윤곽이 건물 외곽과 겹치지 않습니다.')
    if not occupied.any() or not walls:
        raise ValueError('6방향 지도에서 대응할 외벽을 찾지 못했습니다.')
    coords = np.argwhere(occupied)
    by_cell = np.full(occupied.shape, -1)
    by_cell[tuple(coords.T)] = np.arange(len(coords))
    wall_points = [by_cell[tuple(wall.cells.T)] for wall in walls]
    center, span = np.array(occupied.shape) / 2, max(occupied.shape)
    points = (coords + .5 - center) / span
    photo_edges = shared_photo_edges(structure, search_size)
    columns = {wall.label: index for index, wall in enumerate(walls)}
    mesh_edges = {tuple(sorted(columns[label] for label in edge['walls'])):
                  (np.asarray([edge['from_xyz'], edge['to_xyz']]) - center) / span
                  for edge in shared_edge_candidates(walls)} if photo_edges else {}
    box = locations.min(axis=0)[::-1] + 1, locations.max(axis=0)[::-1] - 1

    def trial(pose):
        return evaluate_pose(points, walls, wall_points, photo_mask, photo_walls, box, pose, photo_edges, mesh_edges)

    if poses is not None:
        return sorted((trial(pose) for pose in poses), key=lambda result: -result.score)
    coarse = [trial(Pose(yaw, elevation, distance)) for yaw in range(0, 360, 15)
              for elevation in (-15, 0, 15, 30) for distance in (1.8, 4.)]
    ranked = sorted(coarse, key=lambda result: -result.score)
    # Recheck the leading distinct camera directions on a finer grid.
    seeds = []
    for candidate in ranked:
        if all(angle_distance(seed.yaw, candidate.pose.yaw) >= 22 for seed in seeds):
            seeds.append(candidate.pose)
        if len(seeds) == 4:
            break
    fine = {Pose((seed.yaw + yaw) % 360, seed.elevation + tilt, seed.distance)
            for seed in seeds for yaw in (-8, -4, 0, 4, 8) for tilt in (-6, 0, 6)}
    return sorted([*coarse, *(trial(pose) for pose in sorted(fine, key=lambda p: (p.yaw, p.elevation, p.distance)))],
                  key=lambda result: -result.score)


def angle_distance(first, second):
    return abs((first - second + 180) % 360 - 180)


def alignment_records(ranked, structure, walls):
    best = ranked[0]
    support = sum(best.wall_scores[row, column] >= MIN_WALL_OVERLAP
                  for row, column in best.assignment.items())
    records = []
    for index, observed in enumerate(structure.walls):
        chosen = best.assignment.get(index)
        record = {'photo_wall': observed.id}
        records.append(record)
        if chosen is None:
            record.update(status='held', reason='no_visible_wall')
            continue
        score = best.wall_scores[index, chosen]
        alternatives = [other for other in ranked if other.assignment.get(index) not in (None, chosen)
                        and other.wall_scores[index, other.assignment[index]] >= MIN_WALL_OVERLAP]
        margin = best.score - alternatives[0].score if alternatives else None
        similar = sorted((float(value) for column, value in enumerate(best.wall_scores[index]) if column != chosen),
                         reverse=True)
        record.update(wall=walls[chosen].label, direction=walls[chosen].direction,
                      overlap=round(float(score), 3), pose_margin=round(margin, 3) if margin is not None else None)
        if alternatives:
            alternative = alternatives[0].assignment[index]
            record['alternative_wall'] = walls[alternative].label
        if best.silhouette_overlap < MIN_SILHOUETTE or score < MIN_WALL_OVERLAP:
            record.update(status='held', reason='insufficient_overlap')
        elif support < 2:
            record.update(status='held', reason='insufficient_independent_wall_support')
        elif ((margin is not None and margin < MIN_WALL_MARGIN)
              or (similar and score - similar[0] < MIN_WALL_MARGIN)):
            record.update(status='held', reason='ambiguous_wall')
        else:
            record.update(status='linked')
    return records


def split_projection_reason(baseline, candidate, left, right, walls):
    first, second = candidate.assignment.get(left), candidate.assignment.get(right)
    if first is None or second is None:
        return 'missing_split_wall'
    if FACES[walls[first].direction].axis == FACES[walls[second].direction].axis:
        return 'split_walls_share_axis'
    if min(candidate.wall_scores[left, first], candidate.wall_scores[right, second]) < MIN_WALL_OVERLAP:
        return 'insufficient_split_wall_overlap'
    if candidate.edge_scores.get((left, right), 0.) < MIN_SPLIT_EDGE_AGREEMENT:
        return 'split_corner_not_supported'
    if candidate.silhouette_overlap < max(MIN_SILHOUETTE, baseline.silhouette_overlap - MAX_SPLIT_SILHOUETTE_LOSS):
        return 'split_reduces_silhouette_overlap'
    return None


def leading_wall_assignments(ranked, structure, walls):
    records, seen = [], set()
    for projection in ranked:
        assignment = tuple(projection.assignment.get(index) for index in range(len(structure.walls)))
        if assignment in seen:
            continue
        seen.add(assignment)
        matches = {structure.walls[index].id: walls[wall].label for index, wall in projection.assignment.items()}
        records.append({'yaw': projection.pose.yaw, 'elevation': projection.pose.elevation,
                        'score': round(projection.score, 3), 'walls': matches})
        if len(records) == 3:
            break
    return records


def independent_wall_indices(structure, parts):
    masks = [image_polygon((RESOLUTION, RESOLUTION), wall.outline_xy) for wall in structure.walls]
    joined = masks[parts[0]] | masks[parts[1]]
    return [index for index, mask in enumerate(masks) if index not in parts
            and np.count_nonzero(mask & joined) <= .10 * np.count_nonzero(mask)]


def validation_winner(groups, witnesses):
    votes = {}
    for name in witnesses:
        ranked = sorted(groups, key=lambda direction: -groups[direction]['median_overlap'][name])
        if len(ranked) < 2:
            continue
        winner, runner_up = (groups[direction] for direction in ranked[:2])
        first, second = winner['median_overlap'][name], runner_up['median_overlap'][name]
        if winner['poses'] >= 2 and first >= MIN_WALL_OVERLAP and first - second >= MIN_VALIDATION_GAIN:
            votes.setdefault(ranked[0], []).append(name)
    if len(votes) == 1:
        return next(iter(votes.items()))
    return None, []


def validate_split_orientation(occupied, walls, size, structure, ranked, splits):
    split = next((record for record in splits if record['status'] == 'split'), None)
    if split is None:
        return ranked, {'status': 'not_needed'}
    names = [wall.id for wall in structure.walls]
    parts = tuple(names.index(name) for name in split['parts'])
    witnesses = independent_wall_indices(structure, parts)
    report = {'status': 'held', 'fit_photo_walls': split['parts'],
              'validation_photo_walls': [names[index] for index in witnesses]}
    if not witnesses:
        return ranked, report | {'reason': 'no_independent_photo_wall'}

    fit_structure = structure.model_copy(update={'walls': [structure.walls[index] for index in parts]})
    fits = search_registration(occupied, walls, size, fit_structure)
    compatible = [fit for fit in fits if split_projection_reason(ranked[0], fit, 0, 1, walls) is None]
    if not compatible:
        return ranked, report | {'reason': 'no_split_orientation'}

    grouped = {}
    for fit in compatible:
        if compatible[0].score - fit.score > MAX_ORIENTATION_FIT_GAP:
            break
        direction = tuple(walls[fit.assignment[index]].direction for index in (0, 1))
        group = grouped.setdefault(direction, {})
        if len(group) < 3:
            group.setdefault(fit.pose, fit)
    fitted_poses = [pose for group in grouped.values() for pose in group]
    full = {view.pose: view for view in search_registration(occupied, walls, size, structure, poses=fitted_poses)}
    groups = {}
    for direction, group in grouped.items():
        overlaps = {names[index]: [] for index in witnesses}
        for pose, fit in group.items():
            available = [index for index in range(len(walls)) if index not in fit.assignment.values()]
            for index in witnesses:
                scores = full[pose].wall_scores[index, available]
                overlaps[names[index]].append(float(scores.max()) if len(scores) else 0.)
        groups[direction] = {'poses': len(group), 'median_overlap': {name: float(np.median(values))
                                                                    for name, values in overlaps.items()}}

    direction, supporting = validation_winner(groups, report['validation_photo_walls'])
    report['candidates'] = [{'directions': list(pair), 'poses': values['poses'],
                             'median_overlap': {name: round(value, 3) for name, value in values['median_overlap'].items()}}
                            for pair, values in groups.items()]
    if direction is None:
        return ranked, report | {'reason': 'independent_wall_does_not_distinguish_orientations'}

    selected = []
    supporting_indices = [names.index(name) for name in supporting]
    for pose, fit in grouped[direction].items():
        projection = full[pose]
        if any(projection.assignment.get(index) != fit.assignment[row] for row, index in enumerate(parts)):
            continue
        if all(index in projection.assignment
               and projection.wall_scores[index, projection.assignment[index]] >= MIN_WALL_OVERLAP
               for index in supporting_indices):
            selected.append(projection)
    if not selected:
        return ranked, report | {'reason': 'no_joint_assignment_for_validated_orientation'}
    report.update(status='resolved', directions=list(direction), supported_by=supporting)
    return sorted(selected, key=lambda projection: -projection.score), report


def search_with_photo_cuts(occupied, walls, image, structure):
    baseline = search_registration(occupied, walls, image.size, structure)
    if len(structure.walls) == 8:
        return structure, baseline, []
    gray = edge_image(image)
    candidates = [(cut, index) for index, wall in enumerate(structure.walls)
                  for cut in wall_cuts(gray, wall.outline_xy)]
    confirmed = {record['photo_wall']: record['wall'] for record in alignment_records(baseline, structure, walls)
                 if record['status'] == 'linked'}
    accepted, records = [], []
    # Recheck a few distinct lines. One accepted cut is enough to re-evaluate this photo.
    for cut, index in sorted(candidates, key=lambda item: -item[0].score)[:4]:
        parent = structure.walls[index]
        parts = [PhotoWall(id=f'{parent.id[:33]}_{side}', outline_xy=polygon)
                 for side, polygon in zip(('left', 'right'), cut.parts)]
        revised_walls = structure.walls[:index] + parts + structure.walls[index + 1:]
        if len({wall.id for wall in revised_walls}) != len(revised_walls):
            continue
        revised = structure.model_copy(update={'walls': revised_walls})
        record = {'photo_wall': parent.id, 'parts': [part.id for part in parts], 'line_xy': cut.line,
                  'line_support': round(cut.support, 3)}
        records.append(record)
        try:
            projections = search_registration(occupied, walls, image.size, revised)
        except ValueError:
            record.update(status='held', reason='split_photo_outline_not_usable')
            continue
        best = projections[0]
        record['shared_edge_agreement'] = round(best.edge_scores.get((index, index + 1), 0.), 3)
        reason = split_projection_reason(baseline[0], best, index, index + 1, walls)
        if reason is None and confirmed:
            linked = {entry['photo_wall']: entry['wall'] for entry in alignment_records(projections, revised, walls)
                      if entry['status'] == 'linked'}
            if any(name != parent.id and linked.get(name) != wall for name, wall in confirmed.items()):
                reason = 'split_disturbs_confirmed_wall'
            elif parent.id in confirmed and not all(part.id in linked for part in parts):
                reason = 'split_parts_are_ambiguous'
        if reason is None:
            record.update(status='held', reason='stronger_split_available')
            accepted.append((revised, projections, record))
        else:
            record.update(status='held', reason=reason)
    if not accepted:
        return structure, baseline, records
    revised, projections, chosen = max(accepted, key=lambda item: (item[2]['shared_edge_agreement'], item[1][0].score))
    chosen['status'] = 'split'
    chosen.pop('reason')
    return revised, projections, records


def requested_photo_structure(path):
    prompt = (
        'Use the two copies of the same building photo to trace geometry in this photo. '
        'Return one exterior building_outline_xy polygon in clockwise order. Walk all the way around the '
        'outside. Include the leftmost, rightmost, highest and lowest building points and every major turn '
        'where a roof overhang, porch, or balcony extends the outline. Never cut diagonally through a visible '
        'wall or across a covered porch. Check that all returned walls are enclosed by this polygon. '
        'Ignore vegetation, fences, roads, neighboring buildings and small details such as chimney pots. '
        'Also report each clearly visible major vertical wall area as one walls entry with a short lowercase '
        'id and outline_xy. Trace their external boundaries; include area occupied by their doors and windows. '
        'Give a visible triangular gable and the rectangular wall below it separate entries when a roof '
        'divides them. Also separate walls on either side of a setback or protruding corner. '
        'Outline visible surfaces only. Stop where a neighboring plane or occlusion begins. '
        'Coordinates are [x,y], integer 0 to 1000 over the full image, ordered around each boundary. '
        'The second image has coordinate guides. Use three to 32 vertices for each polygon.'
    )
    with Image.open(path) as photo:
        parts = [{'text': prompt}, image_part(photo), image_part(coordinate_guide(photo))]
    return read_plan(request_review_stage(parts, PhotoStructure, '사진 외벽 윤곽'), PhotoStructure)


def load_photo_structure(path, photo, digest):
    if path is None:
        return requested_photo_structure(photo), 'api'
    evidence = read_json(path)
    if evidence.get('format') != EVIDENCE_FORMAT or evidence.get('photo_sha256') != digest:
        raise ValueError('사진 윤곽과 초안의 원본 사진이 일치하지 않습니다.')
    return PhotoStructure.model_validate(evidence['structure']), 'replay'


def render_alignment(photo, result, records, walls, structure, splits):
    with Image.open(photo) as source:
        image = source.convert('RGB')
    silhouette = Image.fromarray(result.silhouette).resize(image.size, Image.Resampling.NEAREST)
    tint_mask(image, silhouette, '#b4cde7', opacity=0)
    for index, assignment in result.assignment.items():
        mask = Image.fromarray(result.wall_masks[assignment]).resize(image.size, Image.Resampling.NEAREST)
        wall = walls[assignment]
        if not mask.getbbox():
            continue
        color = wall.color if records[index]['status'] == 'linked' else '#f4bc75'
        tint_mask(image, mask, color, opacity=50 if records[index]['status'] == 'linked' else 18)
        label = wall.label if records[index]['status'] == 'linked' else f'{wall.label}?'
        wall_tag(image, label_point(np.asarray(mask) > 0), label, color)
    draw = ImageDraw.Draw(image)
    scale = (np.asarray(image.size) - 1) / 1000
    outline = np.rint(np.asarray(structure.building_outline_xy) * scale).astype(int)
    points = list(map(tuple, outline))
    draw.line(points + points[:1], fill='#fff3ca', width=2)
    for observed in structure.walls:
        polygon = np.rint(np.asarray(observed.outline_xy) * scale).astype(int)
        for x, y in polygon:
            draw.rectangle((x - 2, y - 2, x + 2, y + 2), fill='#fff3ca', outline='#26303a')
    for split in splits:
        if split['status'] == 'split':
            line = np.rint(np.asarray(split['line_xy']) * scale).astype(int)
            draw.line(list(map(tuple, line)), fill='#182430', width=5)
            draw.line(list(map(tuple, line)), fill='#6bd6c9', width=2)
    return image


def align_mesh_photo(directory: Path, out: Path, *, evidence_path=None):
    job = read_json(directory / 'review.json')
    if job.get('format') != JOB_FORMAT:
        raise ValueError('6방향 검토 초안을 지정해 주세요.')
    if out.exists():
        raise ValueError('새 정합 결과 폴더를 지정해 주세요.')
    inputs = job['inputs']
    check_inputs(directory, inputs)
    photo = directory / 'photo.jpg'
    structure, origin = load_photo_structure(evidence_path, photo, inputs['photo_sha256'])
    _, _, _, occupied, depths, _ = load_grid(directory / 'model.glb', inputs['extent'], inputs['front_yaw'])
    walls = detect_walls(occupied, depths)
    with Image.open(photo) as image:
        revised, results, splits = search_with_photo_cuts(occupied, walls, image, structure)
        initial_assignments = leading_wall_assignments(results, revised, walls)
        results, orientation = validate_split_orientation(occupied, walls, image.size, revised, results, splits)
        if orientation['status'] != 'not_needed':
            orientation['assignments_before_validation'] = initial_assignments
    best = results[0]
    records = alignment_records(results, revised, walls)
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.wall-align-', dir=out.parent) as temporary:
        stage = Path(temporary) / 'alignment'
        stage.mkdir()
        write_json(stage / 'photo-evidence.json', {'format': EVIDENCE_FORMAT, 'photo_sha256': inputs['photo_sha256'],
                                                   'structure': structure.model_dump(mode='json')})
        render_alignment(photo, best, records, walls, revised, splits).save(stage / 'photo-alignment.png')
        write_json(stage / 'wall-alignment.json', {'photo_source': origin, 'mesh_sha256': inputs['mesh_sha256'],
                                                   'inputs': inputs,
                                                   'yaw': best.pose.yaw, 'elevation': best.pose.elevation,
                                                   'camera_distance': best.pose.distance,
                                                   'analysis_size_xy': list(best.silhouette.shape[::-1]),
                                                   'projection_scale': round(best.projection_scale, 5),
                                                   'projection_offset_xy': np.round(best.offset, 5).tolist(),
                                                   'silhouette_overlap': round(best.silhouette_overlap, 3),
                                                   'shared_edge_agreement': round(best.corner_score, 3),
                                                   'score': round(best.score, 3), 'walls': records,
                                                   'leading_assignments': leading_wall_assignments(results, revised, walls),
                                                   'orientation_validation': orientation,
                                                   'photo_walls_used': [wall.model_dump(mode='json') for wall in revised.walls],
                                                   'wall_splits': splits})
        stage.rename(out)
    count = sum(record['status'] == 'linked' for record in records)
    cut_count = sum(split['status'] == 'split' for split in splits)
    print(f'외벽 {cut_count}곳 분리 · 사진 외벽 {count}/{len(records)}개 대응 - {out}')
