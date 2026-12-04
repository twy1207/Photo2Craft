"""Joint photo and Clay review of simple glazed and open outlines."""
from collections import Counter
from dataclasses import dataclass, replace
from typing import Literal

import numpy as np
from PIL import Image, ImageDraw
from pydantic import Field, StrictInt, field_validator

from .clay import RESOLUTION, camera_axes, clay_yaw, overlap, project, raster_mask
from .compile import COLORS
from .model import Material, Model
from .photo_review import PhotoWallLandmarks, WindowPolygon, image_part, request_review_stage, review_entries
from .topology import components
from .windows import projected_mask_outline, valid_outline, wall_panel


class FacadeFeature(Model):
    id: str = Field(min_length=1, max_length=48)
    kind: Literal['window', 'opening', 'uncertain']
    wall: StrictInt | None
    view: StrictInt | None
    photo_outline_xy: WindowPolygon
    clay_outline_xy: WindowPolygon | None


class FacadeRow(Model):
    wall: StrictInt
    count: StrictInt = Field(ge=1, le=64)
    ordered_ids: list[str] = Field(max_length=64)


class FacadeReview(Model):
    wall_material: Material
    base_material: Material
    roof_material: Material
    walls: list[PhotoWallLandmarks]
    features: list[FacadeFeature]
    rows: list[FacadeRow] = Field(default_factory=list)

    @field_validator('features', mode='before')
    @classmethod
    def keep_valid_features(cls, value, info):
        return review_entries(value, FacadeFeature, 'joint', info.context)

    @field_validator('rows', mode='before')
    @classmethod
    def keep_valid_rows(cls, value, info):
        return review_entries(value, FacadeRow, 'row', info.context)


@dataclass(frozen=True)
class Aperture:
    axis: int
    columns: np.ndarray
    mesh_columns: int
    middle_depth: float


def through_apertures(original, depths):
    """Find enclosed ray-clear regions and keep their already empty voxel columns."""
    result = []
    for axis in (0, 2):
        hits = np.isfinite(depths[axis][0])
        clear = ~original.any(axis=axis)
        width, height = hits.shape
        for part in components((~hits)[..., None]):
            if len(part) < 4 or any(u in (0, width - 1) or v in (0, height - 1) for u, v, _ in part):
                continue
            coords = np.array(sorted(part))[:, :2]
            columns = coords[clear[tuple(coords.T)]]
            if len(columns) < 4:
                continue
            neighbors = np.vstack([coords + step for step in ((1, 0), (-1, 0), (0, 1), (0, -1))])
            neighbors = np.unique(neighbors[hits[tuple(neighbors.T)]], axis=0)
            boundary = tuple(neighbors.T)
            front = np.median(depths[axis][0][boundary])
            back = np.median(depths[axis][1][boundary])
            result.append(Aperture(axis, columns, len(coords), float((front + back) * .5)))
    return sorted(result, key=lambda aperture: (aperture.axis, tuple(aperture.columns[0])))


def aperture_views(apertures, vertices, faces, grid, views):
    candidates = {view: {} for view in views}
    if not apertures:
        return candidates
    for view in views:
        yaw = clay_yaw(view)
        ground, _, _ = camera_axes(yaw)
        foreground = raster_mask(project(vertices, yaw)[faces])
        for index, aperture in enumerate(apertures, 1):
            if abs(grid.rotation[aperture.axis] @ ground) < .45:
                continue
            quads = np.zeros((len(aperture.columns), 4, 3))
            quads[..., aperture.axis] = aperture.middle_depth
            plane = [axis for axis in range(3) if axis != aperture.axis]
            quads[..., plane] = aperture.columns[:, None] + [[0, 0], [1, 0], [1, 1], [0, 1]]
            pixels = raster_mask(project(grid.world_points(quads), yaw)) & ~foreground
            if pixels.sum() >= 12:
                candidates[view][index] = pixels
    return candidates


def protect_through_air(air, apertures):
    for aperture in apertures:
        plane = np.moveaxis(air, aperture.axis, -1)
        plane[tuple(aperture.columns.T)] = True


def measured_entrance(outline, wall, grid, occupied, depths):
    """Protect the existing mouth of a portal even when there is a rear wall."""
    axis = wall.axis
    across = 2 - axis
    # The mouth must already be open for three consecutive blocks behind the facade.
    step = -1 if wall.side else 1
    levels = wall.level + step * np.arange(3)
    if np.any((levels < 0) | (levels >= occupied.shape[axis])):
        return None
    left, right, bottom, top = wall.bounds
    u, y = np.meshgrid(np.arange(left, right), np.arange(bottom, top), indexing='ij')
    points = np.zeros((*u.shape, 3))
    points[..., axis] = wall.level + wall.side
    points[..., across] = u + .5
    points[..., 1] = y + .5
    screen = np.rint(project(grid.world_points(points), clay_yaw(wall.view))).astype(int)
    in_view = ((screen >= 0) & (screen < RESOLUTION)).all(axis=-1)
    inside = np.zeros(u.shape, dtype=bool)
    x_px, y_px = screen[in_view].T
    inside[in_view] = outline[y_px, x_px]
    if inside.sum() < 4:
        return None
    # Use a measured side of the GLB and confirm the same depth is clear in the draft.
    depth = depths[axis][wall.side]
    if axis == 0:
        depth = depth.T
    setback = step * (depth[u, y] - (wall.level + wall.side))
    volume = np.moveaxis(occupied, (across, 1, axis), (0, 1, 2))
    clear = (setback >= 2.5) & ~volume[u[..., None], y[..., None], levels].any(axis=-1)
    near = np.abs(depth - (wall.level + wall.side)) <= 1.5
    portion = inside & clear
    # An opening needs visible wall on both sides across at least two rows.
    for row in np.flatnonzero(portion.any(axis=0)):
        span = u[:, row][portion[:, row]]
        height = int(y[0, row])
        if not (near[max(left, span[0] - 2):span[0], height].any()
                and near[span[-1] + 1:min(right, span[-1] + 3), height].any()):
            portion[:, row] = False
    if portion.sum() < max(4, .65 * inside.sum()) or portion.any(axis=0).sum() < 2:
        return None
    cells = np.zeros((int(portion.sum()), 3, 3), dtype=int)
    cells[..., across] = u[portion][:, None]
    cells[..., 1] = y[portion][:, None]
    cells[..., axis] = levels
    return cells.reshape(-1, 3)


def match_aperture(pixels, candidates):
    scores = sorted(((overlap(pixels, mask), index) for index, mask in candidates.items()), reverse=True)
    if scores and scores[0][0] >= .25 and (len(scores) == 1 or scores[0][0] - scores[1][0] >= .08):
        return scores[0][1]
    return None


def separate_window_rows(placements, rows, walls):
    """Keep one existing wall column between independently identified row windows."""
    checked = list(placements)
    by_id = {placement.window.id: index for index, placement in enumerate(placements)}
    appearances = Counter(label for row in rows for label in row.ordered_ids)
    reports, rejected = [], set()
    for row in rows:
        labels = row.ordered_ids
        report = {'wall': row.wall, 'photo_count': row.count, 'ordered_ids': labels, 'separators': []}
        reports.append(report)
        if (row.wall not in walls or row.count != len(labels)
                or any(appearances[label] != 1 for label in labels)):
            report['reason'] = 'unverified_row_count_or_ids'
            continue
        wall = walls[row.wall]
        axis = 2 - wall.axis
        direction = -1 if wall.reverse_u else 1
        for left_id, right_id in zip(labels, labels[1:]):
            if left_id not in by_id or right_id not in by_id:
                continue
            left_index, right_index = by_id[left_id], by_id[right_id]
            left, right = checked[left_index], checked[right_index]
            if left.wall != row.wall or right.wall != row.wall:
                continue
            left_photo = np.asarray(left.window.photo_outline_xy)
            right_photo = np.asarray(right.window.photo_outline_xy)
            # A common lintel may span the group, but the photo must show distinct openings.
            if left_photo[:, 0].max() >= right_photo[:, 0].min():
                continue
            l_y, r_y = left.cells[:, 1], right.cells[:, 1]
            height = min(l_y.max(), r_y.max()) - max(l_y.min(), r_y.min()) + 1
            if height < .5 * (min(np.ptp(l_y), np.ptp(r_y)) + 1):
                continue
            l_u, r_u = direction * left.cells[:, axis], direction * right.cells[:, axis]
            if l_u.max() + 1 < r_u.min():
                continue
            l_middle = (l_u.min() + l_u.max()) / 2
            r_middle = (r_u.min() + r_u.max()) / 2
            gap = round((l_middle + r_middle) / 2)
            keep_left, keep_right = l_u < gap, r_u > gap
            if not (l_middle < gap < r_middle and keep_left.sum() >= .5 * len(l_u)
                    and keep_right.sum() >= .5 * len(r_u)):
                rejected.update((left_index, right_index))
                continue
            checked[left_index] = replace(left, cells=left.cells[keep_left], glass=left.glass[keep_left])
            checked[right_index] = replace(right, cells=right.cells[keep_right], glass=right.glass[keep_right])
            report['separators'].append({'axis': axis, 'column': direction * gap,
                                         'left': left_id, 'right': right_id})
    return checked, reports, rejected


def verify_facade_features(proposals, apertures, view_apertures, walls, grid, original, depths):
    air = np.zeros_like(original)
    protect_through_air(air, apertures)
    windows, openings, skipped = [], [], []
    ids = Counter(feature.id for feature in proposals)
    for feature in proposals:
        record = {'name': feature.id, 'kind': feature.kind, 'view': feature.view, 'proposed_wall': feature.wall,
                  'photo_polygon': feature.photo_outline_xy, 'clay_polygon': feature.clay_outline_xy}
        if ids[feature.id] != 1:
            skipped.append({**record, 'reason': 'duplicate_feature_id'})
            continue
        if feature.kind == 'uncertain':
            skipped.append({**record, 'reason': 'ambiguous_feature'})
            continue
        try:
            valid_outline(feature.photo_outline_xy)
            if feature.view not in view_apertures or feature.clay_outline_xy is None:
                raise ValueError('no_matching_clay_outline')
            outline = valid_outline(feature.clay_outline_xy)
            pixels = raster_mask([outline * (RESOLUTION - 1)])
            shown = view_apertures[feature.view]
            aperture = match_aperture(pixels, shown)
            wall = walls.get(feature.wall)
            cells = (measured_entrance(pixels, wall, grid, original, depths)
                     if aperture is None and wall is not None and wall.view == feature.view else None)
            if feature.kind == 'window':
                if aperture is not None or any((pixels & opening).sum() >= .5 * pixels.sum()
                                               for opening in shown.values()):
                    raise ValueError('window_overlaps_through_opening')
                if cells is not None:
                    raise ValueError('window_overlaps_open_entrance')
                windows.append(feature.model_dump(exclude={'kind'}) | {'trim_color': None})
                continue
            if aperture is not None:
                openings.append({**record, 'method': 'through_mesh', 'aperture': aperture})
                continue

            if cells is None:
                raise ValueError('no_measured_opening')
            air[tuple(cells.T)] = True
            openings.append({**record, 'method': 'open_entrance', 'protected_air': len(cells)})
        except ValueError as exc:
            skipped.append({**record, 'reason': str(exc)})
    measured = [{'id': index, 'axis': aperture.axis, 'mesh_columns': aperture.mesh_columns,
                 'clear_columns': len(aperture.columns),
                 'clay_views': [view for view, shown in view_apertures.items() if index in shown]}
                for index, aperture in enumerate(apertures, 1)]
    return windows, openings, skipped, measured, air


def request_facade_review(directory, views, walls, apertures):
    prompt = (
        'Start with the color photo. Scan each visible facade from top to bottom and return every distinct glazed '
        'window with a recognizable frame, including small upper and side windows. Also identify genuinely open '
        'spaces (pass-throughs, open entrances and arches). Use Clay to locate the features in the geometry. '
        'For each physical feature give its kind: window for known glazing, opening for a clear empty entrance or '
        'passage, or uncertain when glass, shadow, and a hole cannot be distinguished. Appearance in the photo '
        'indicates glass; Clay shows which wall the feature is on and whether there is depth. A dark patch or a '
        'shallow recess alone does not establish an opening. Check each cyan Air outline first: ray measurements '
        'confirm the GLB is open there. When the photo shows sky, a rear scene, or unobstructed space through the '
        'same feature, report an opening and include its full perimeter. When the photo clearly shows glazing '
        'there instead, report uncertain. A known glazed area is one window regardless of '
        'mullions, curtains, furniture or reflections. Exclude closed opaque doors, clocks, opaque louvers '
        'and ventilation grilles. For each visible row of repeated windows, first count the separate frames in '
        'the photo by wall and floor. Two adjacent frames with masonry between them are two windows even when '
        'they share a sill or merge in Clay. Return one features entry per frame. In rows give the matching '
        'wall, count visible in the photo, and ordered_ids of the features from photo left to right. Include an '
        'ID even when its feature has no confident Clay match. Exclude standalone windows from rows. '
        'Give a simple outer polygon following the full envelope (3 to 8 points). Use a full rectangle for simple '
        'windows, and a few extra points when a large curved or pointed shape matters. Use unique feature IDs. '
        'Use [x,y] with integer values 0 to 1000 normalized to the full unannotated image, with [0,0] at its top left. '
        'Return photo_outline_xy in the full color photo and clay_outline_xy independently in the plain Clay view. '
        'Wall IDs and opening marks on the annotated Clay panel are references only. Set view to that Clay number '
        'and wall to the matching W number when available. Keep a recognizable photo window in the list even when '
        'its Clay match is unclear. In that case set clay_outline_xy and view to null. A feature may have wall '
        'null and a valid Clay outline. Supply wall corner coordinates in '
        'the color photo in the order Wn.1 through Wn.4 when clear, otherwise null. Use only main wall, base, and '
        'roof finishes and wall overrides seen in the color photo. Palette: '
        + ', '.join(name for name in COLORS if name != 'glass') + '.'
    )
    with Image.open(directory / 'photo.jpg') as photo:
        parts = [{'text': prompt}, {'text': 'Full color source photo.'}, image_part(photo)]
    for view in views:
        shown = [(number, wall) for number, wall in walls.items() if wall.view == view]
        with Image.open(directory / 'clay' / f'view-{view:02d}.jpg') as clay:
            annotation = wall_panel(clay, shown, annotated_only=True)
            draw = ImageDraw.Draw(annotation)
            for index, pixels in apertures[view].items():
                outline = projected_mask_outline(pixels) * (annotation.width - 1)
                points = [tuple(point) for point in outline]
                draw.line([*points, points[0]], fill='#67e8f9', width=2)
                y, x = np.argwhere(pixels).mean(axis=0) * (annotation.width - 1) / (RESOLUTION - 1)
                draw.text((x, y), f'Air {index}', fill='#67e8f9', anchor='mm', stroke_width=2, stroke_fill='black')
            parts.extend(({'text': f'Plain Clay view {view} to trace outlines.'}, image_part(clay),
                          {'text': f'Annotated Clay {view}. Air labels mark geometric through-space candidates.'},
                          image_part(annotation)))
    return request_review_stage(parts, FacadeReview, '사진과 Clay', max_output_tokens=8192)
