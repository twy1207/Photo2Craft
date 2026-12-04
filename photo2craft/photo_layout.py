"""Build photo-led wall details and uniform materials on a measured block grid."""
from base64 import b64encode
from dataclasses import dataclass, replace
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory
from typing import Literal
from urllib.error import HTTPError

import numpy as np
from PIL import Image, ImageColor, ImageDraw
from pydantic import Field, StrictInt, ValidationError, ValidationInfo, field_validator, model_validator

from .analyze import api_schema, generate_content, read_plan
from .clay import RESOLUTION, clay_yaw, overlap, project, raster_mask
from .compile import COLORS
from .feature_review import (FacadeReview, aperture_views, request_facade_review, separate_window_rows, through_apertures,
                             verify_facade_features)
from .floor import apply_floor_plan
from .gemini_auth import load_review_key
from .mesh import REVIEW_FORMAT, build_from_grid
from .model import Material, Model
from .photo_review import (PhotoWallLandmarks, compound_window_ids, consistent_window_centers, image_part, merge_projected_review,
                           numbered_source, request_projected_review, review_inputs)
from .posts import straighten_posts
from .refine import SurfaceRegion, apply_regions, numbered_view
from .surface_review import GEMINI_MODEL, JOB_FORMAT, draft_materials, load_grid, write_json
from .surfaces import exposed_levels, move_boundary, surface_steps
from .textures import match_colors
from .topology import keeps_connections
from .windows import (Coordinate, Point, candidate_walls, connected_wall_faces, extend_to_recess,
                      project_outline, projected_mask_outline, recessed_wall_masks, valid_outline, visible_face_ids, wall_faces,
                      wall_panel, wall_projection, window_cells, window_mask_cells, window_preview, window_texture_cells,
                      within)


WindowBounds = tuple[Coordinate, Coordinate, Coordinate, Coordinate]


class PhotoWindow(Model):
    name: str = Field(min_length=1, max_length=48)
    feature: Literal['window', 'door', 'opaque_panel'] = 'window'
    shape: Literal['rectangle', 'rises_left', 'rises_right']
    bounds: WindowBounds
    row: StrictInt | None = None
    glazing_bounds: WindowBounds | None = None
    frame_material: Material | None = None

    @field_validator('shape', mode='before')
    @classmethod
    def normalize_rectangle(cls, value):
        return 'rectangle' if value == 'rect' else value

    @field_validator('glazing_bounds', 'frame_material', mode='wrap')
    @classmethod
    def keep_valid_style(cls, value, handler):
        try:
            return handler(value)
        except ValidationError:
            return None

    @model_validator(mode='after')
    def validate_bounds(self):
        left, bottom, right, top = self.bounds
        if left >= right or bottom >= top:
            raise ValueError('window bounds must be ordered left, bottom, right, top')
        if self.frame_material == 'glass':
            self.frame_material = None
        if self.glazing_bounds is not None:
            x0, y0, x1, y1 = self.glazing_bounds
            if self.shape != 'rectangle' or not (left <= x0 < x1 <= right and bottom <= y0 < y1 <= top):
                self.glazing_bounds = None
        return self


class PhotoWall(Model):
    wall: StrictInt
    material: Material
    windows: list[PhotoWindow]

    @field_validator('windows', mode='before')
    @classmethod
    def keep_valid_windows(cls, value, info: ValidationInfo):
        if info.context is None:
            return value
        skipped = info.context['skipped_windows']
        wall = info.data.get('wall')
        if not isinstance(value, list):
            skipped.append({'wall': wall, 'reason': 'invalid_window_list'})
            return []

        valid = []
        for index, proposal in enumerate(value, 1):
            try:
                valid.append(PhotoWindow.model_validate(proposal))
            except ValidationError as exc:
                errors = exc.errors(include_context=False, include_input=False, include_url=False)
                fields = sorted({str(error['loc'][0]) if error['loc'] else 'bounds' for error in errors})
                name = proposal.get('name') if isinstance(proposal, dict) else None
                skipped.append({'wall': wall, 'index': index,
                                'name': name if isinstance(name, str) else f'window {index}',
                                'reason': 'invalid_window_proposal', 'fields': fields})
        return valid


class RoofMaterial(Model):
    roof: StrictInt
    material: Material


class PhotoMaterials(Model):
    wall_material: Material
    base_material: Material
    roof_material: Material
    roofs: list[RoofMaterial]


class PhotoLayout(PhotoMaterials):
    walls: list[PhotoWall]


class ProjectedWindow(Model):
    id: str = Field(min_length=1, max_length=48)
    wall: StrictInt | None
    view: StrictInt | None
    photo_outline_xy: list[Point] = Field(min_length=3, max_length=16)
    clay_outline_xy: list[Point] | None = Field(min_length=3, max_length=16)
    trim_color: str | None


class ProjectedPhotoLayout(PhotoMaterials):
    walls: list[PhotoWallLandmarks]
    features: list[ProjectedWindow]

    @field_validator('features', mode='before')
    @classmethod
    def keep_valid_features(cls, value, info: ValidationInfo):
        if not isinstance(value, list) or info.context is None:
            return value
        skipped = info.context['skipped_windows']
        valid = []
        for index, proposal in enumerate(value, 1):
            try:
                valid.append(ProjectedWindow.model_validate(proposal))
            except ValidationError:
                feature_id = proposal.get('id') if isinstance(proposal, dict) else None
                skipped.append({'name': feature_id if isinstance(feature_id, str) else f'window {index}',
                                'reason': 'invalid_window_proposal'})
        return valid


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


def grouped_sills(windows, wall):
    # A row hint marks a candidate for alignment. Its measured heights locate the row.
    tolerance = 1000 / (wall.bounds[3] - wall.bounds[2])
    rows = []
    for index, window in sorted(enumerate(windows), key=lambda entry: entry[1].bounds[1]):
        if window.row is None or window.shape != 'rectangle':
            continue
        left, bottom, right, top = window.bounds
        for group in rows:
            if all(abs(bottom - other[1]) <= tolerance and abs(top - other[3]) <= tolerance
                   and min(right, other[2]) <= max(left, other[0]) for _, other in group):
                group.append((index, window.bounds))
                break
        else:
            rows.append([(index, window.bounds)])

    aligned = {}
    for group in rows:
        if len(group) > 1:
            limits = tuple(np.rint(np.median([(bounds[1], bounds[3]) for _, bounds in group], axis=0)).astype(int))
            aligned.update((index, limits) for index, _ in group)
    return aligned


def window_grid(window, wall, row=None, *, allow_small=False):
    u0, u1, y0, y1 = wall.bounds
    left, bottom, right, top = window.bounds
    if row is not None:
        bottom, top = row
    if wall.reverse_u:
        left, right = 1000 - right, 1000 - left
    margins = np.rint(np.array([left, bottom, right, top]) * ((u1-u0)/1000, (y1-y0)/1000,
                                                            (u1-u0)/1000, (y1-y0)/1000)).astype(int)
    x0, v0, x1, v1 = margins + (u0, y0, u0, y0)
    if allow_small:
        x0, v0 = min(x0, u1 - 1), min(v0, y1 - 1)
        x1, v1 = max(x1, x0 + 1), max(v1, v0 + 1)
    elif x1 <= x0 or v1-v0 < 2 or (window.shape != 'rectangle' and x1-x0 < 3):
        raise ValueError('window_too_small')
    width, height = x1-x0, v1-v0
    mask = np.ones((width, height), dtype=bool)
    if window.shape != 'rectangle':
        rise = np.rint(np.linspace(0, height - 1, width)).astype(int)
        if (window.shape == 'rises_left') != wall.reverse_u:
            rise = rise[::-1]
        mask = np.arange(height)[None] <= rise[:, None]
    cells = np.argwhere(mask) + (x0, v0)
    if window.glazing_bounds is not None:
        # Keep the glazing proportions when an opening snaps to a shared sill.
        origin, limit = np.asarray(window.bounds).reshape(2, 2)
        relative = (np.asarray(window.glazing_bounds).reshape(2, 2) - origin) / (limit - origin)
        if wall.reverse_u:
            relative[:, 0] = 1 - relative[::-1, 0]
        gx0, gy0, gx1, gy1 = np.rint(relative * (width, height)).astype(int).ravel()
        if gx0 < gx1 and gy0 < gy1:
            interior = np.zeros_like(mask)
            interior[gx0:gx1, gy0:gy1] = True
            return cells, interior[mask]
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
    return cells, interior[mask]


def apply_photo_layout(original, depths, regions, walls, roofs, layout, *, align_walls=True, protected_air=None,
                       texture=None, floor_plan=None):
    wall_ids = [wall.wall for wall in layout.walls]
    roof_ids = [roof.roof for roof in layout.roofs]
    if (len(set(wall_ids)) != len(wall_ids) or not set(wall_ids) <= walls.keys()
            or len(set(roof_ids)) != len(roof_ids) or not set(roof_ids) <= set(range(1, len(roofs) + 1))):
        raise ValueError('사진 배치 응답에 중복되거나 표시되지 않은 벽·지붕 번호가 있습니다.')
    certain = {i for i, region in enumerate(regions, 1) if region.kind in {'footing', 'roof', 'floor'}}
    occupied, surface_report = apply_regions(original, depths, regions, certain, protected_air=protected_air)
    if align_walls:
        occupied = align_facades(occupied, [walls[number] for number in wall_ids], depths)
    if floor_plan is not None:
        occupied, surface_report['floor_correction'] = apply_floor_plan(occupied, original, depths, floor_plan,
                                                                       protected_air=protected_air)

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
    texture_candidates = []
    proposals, wall_surfaces = [], {}
    for description in layout.walls:
        wall = walls[description.wall]
        windows = []
        for window in description.windows:
            label = window.name.casefold().rstrip('0123456789').replace('_', ' ').replace('-', ' ').split()
            non_window_label = label in (['panel'], ['opaque', 'panel']) or (label and label[-1] in {'door', 'doors'})
            if window.feature == 'door' or (window.feature == 'window' and non_window_label):
                skipped.append({'name': window.name, 'wall': description.wall, 'view': wall.view,
                                'shape': window.shape, 'reason': 'not_a_window'})
                continue
            windows.append(window)
        rows = grouped_sills(windows, wall)
        proposals.extend((description.wall, window, rows.get(index)) for index, window in enumerate(windows))
        wall_surfaces[description.wall] = wall_columns(occupied, wall), facade_level(occupied, wall)

    # Glazing claims the surface before any opaque panels sharing the opening.
    for number, window, row in sorted(proposals, key=lambda proposal: proposal[1].feature == 'opaque_panel'):
        wall = walls[number]
        surface, target = wall_surfaces[number]
        record = {'name': window.name, 'wall': number, 'view': wall.view, 'shape': window.shape}
        panel = window.feature == 'opaque_panel'
        try:
            cells, glass = window_grid(window, wall, row)
            if panel:
                glass[:] = False
            levels = surface[tuple(cells.T)]
            inward = (target - levels) if wall.side else (levels - target)
            near = np.abs(inward) <= 1
            if np.any((levels < 0) | ~(near | (glass & (inward == 2)))) or not near.any():
                raise ValueError('window_leaves_wall')
            key = tuple(wall_blocks(cells, wall, levels).T)
            shared = claimed[key]
            if (shared & (glass | (colors[key] == 'glass'))).any():
                raise ValueError('window_overlaps_another')
        except ValueError as exc:
            reason = str(exc)
            skipped.append({**record, 'reason': reason})
            if texture is not None and not panel and reason in {'window_too_small', 'window_leaves_wall'}:
                points, _ = window_grid(window, wall, row, allow_small=True)
                visible_levels = surface[tuple(points.T)]
                on_wall = (visible_levels >= 0) & (np.abs(visible_levels - target) <= 1)
                if on_wall.sum() >= .7 * len(points):
                    texture_candidates.append((skipped[-1], wall_blocks(points[on_wall], wall, visible_levels[on_wall])))
            continue
        claimed[key] = True
        frame = window.frame_material or 'black_concrete'
        colors[key] = np.where(shared, colors[key], np.where(glass, 'glass', frame))
        placed = panels if panel else applied
        placed.append({**record, 'grid_bounds': [*cells.min(axis=0).tolist(), *cells.max(axis=0).tolist()],
                       'plane': target, 'frame_material': frame, 'glass_blocks': int(glass.sum()),
                       'recessed_glass_blocks': int((glass & (inward > 0)).sum()),
                       'frame_blocks': int((~glass & ~shared).sum())})
    wall_materials = [layout.wall_material, *(wall.material for wall in layout.walls)]
    for item, cells in texture_candidates:
        count = retain_window_texture(colors, texture, original, claimed, cells, wall_materials)
        if count:
            item['preserved_texture_blocks'] = count
    return occupied, before_windows, colors, {'applied': applied, 'panels': panels, 'skipped': skipped}, surface_report


def place_projected_window(window, landmarks, walls, visible, support, *, solid_glass=False):
    view, number = window.view, window.wall
    photo = valid_outline(window.photo_outline_xy)
    if view not in visible:
        raise ValueError('no_matching_clay_outline')
    clay = valid_outline(window.clay_outline_xy) if window.clay_outline_xy is not None else None
    face_ids, faces = visible[view]
    clay_pixels = raster_mask([clay * (RESOLUTION - 1)]) if clay is not None else None
    if number in support and walls[number].view == view and number in landmarks:
        try:
            source = valid_outline(landmarks[number])
            if not within(photo, source):
                raise ValueError('photo_outline_leaves_landmarks')
            transform = wall_projection(source, walls[number].corners)
            mapped = project_outline(photo, transform)
            if np.any((mapped < 0) | (mapped > 1)):
                raise ValueError('projection_outside_view')
            pixels = raster_mask([mapped * (RESOLUTION - 1)])
            agrees = (overlap(clay_pixels, pixels) >= .5 if clay_pixels is not None
                      else (pixels & support[number][face_ids]).sum() >= .9 * pixels.sum())
            if agrees:
                cells, glass = window_mask_cells(pixels, face_ids, faces, support[number], thin_glazing=True,
                                                 solid_glass=solid_glass)
                return number, mapped, cells, glass, 'photo_projection'
        except ValueError:
            pass

    if clay is None:
        raise ValueError('unverified_photo_projection')
    candidates = []
    for candidate, mask in support.items():
        if walls[candidate].view != view:
            continue
        try:
            cells, glass = window_cells(clay, face_ids, faces, mask, thin_glazing=True, solid_glass=solid_glass)
        except ValueError:
            continue
        supported_pixels = int(np.count_nonzero(clay_pixels & mask[face_ids]))
        candidates.append((supported_pixels, candidate, cells, glass))
    candidates.sort(key=lambda item: -item[0])
    if not candidates:
        raise ValueError('no_matching_visible_wall')
    pixels, candidate, cells, glass = candidates[0]
    if (len(candidates) > 1 and pixels - candidates[1][0] < .1 * clay_pixels.sum()
            and set(map(tuple, cells)) != set(map(tuple, candidates[1][2]))):
        raise ValueError('ambiguous_visible_wall')
    return candidate, clay, cells, glass, 'clay_outline'


@dataclass(frozen=True)
class ProjectedPlacement:
    window: ProjectedWindow
    wall: int
    outline: np.ndarray
    cells: np.ndarray
    glass: np.ndarray
    method: str


def disputed_placements(placements):
    footprints = [set(map(tuple, placement.cells)) for placement in placements]
    glazing = [set(map(tuple, placement.cells[placement.glass])) for placement in placements]
    disputes = [(left, right) for left, right in combinations(range(len(placements)), 2)
                if glazing[left] & footprints[right] or glazing[right] & footprints[left]]
    if not disputes:
        return set()
    affected_walls = {placements[index].wall for pair in disputes for index in pair}
    trusted = set()
    for wall in affected_walls:
        group = [index for index, placement in enumerate(placements) if placement.wall == wall]
        photo = [np.asarray(placements[i].window.photo_outline_xy) / 1000 for i in group]
        clay = [np.asarray(placements[i].window.clay_outline_xy) / 1000
                if placements[i].window.clay_outline_xy is not None else placements[i].outline for i in group]
        centers = [np.array([(outline.min(axis=0) + outline.max(axis=0)) / 2 for outline in outlines])
                   for outlines in (photo, clay)]
        agreement = consistent_window_centers(*centers)
        trusted.update(index for index, agrees in zip(group, agreement) if agrees)
    unresolved = set()
    for left, right in disputes:
        if (left in trusted) == (right in trusted):
            unresolved.update((left, right))
        else:
            unresolved.add(right if left in trusted else left)
    return unresolved


def retain_window_texture(result, texture, original, claimed, cells, wall_materials):
    base = max(1, round(original.shape[1] * .12))
    cells = cells[cells[:, 1] >= base]
    key = tuple(np.unique(cells, axis=0).T)
    existing, sampled = result[key], texture[key]
    keep = (original[key] & ~claimed[key] & np.isin(existing, wall_materials)
            & (existing != 'glass') & (sampled != existing) & (sampled != 'glass'))
    result[tuple(axis[keep] for axis in key)] = sampled[keep]
    return int(keep.sum())


def paint_projected_windows(occupied, grid, before, walls, layout, *, depths=None, solid_glass=False, rows=(),
                            original=None, texture=None):
    result = before.copy()
    landmarks = {wall.wall: wall.photo_corners_xy for wall in layout.walls if wall.photo_corners_xy is not None}
    views = {window.view for window in layout.features} & {wall.view for wall in walls.values()}
    visible = {view: visible_face_ids(occupied, grid, clay_yaw(view)) for view in views}
    support = {number: connected_wall_faces(wall, *visible[wall.view], occupied.shape)
               for number, wall in walls.items() if wall.view in visible}
    if (solid_glass and layout.roof_material not in {layout.wall_material, layout.base_material}
            and all(wall.material != layout.roof_material for wall in layout.walls)):
        for number, mask in support.items():
            _, faces = visible[walls[number].view]
            mask[mask] &= before[tuple(faces[mask, 2:].T)] != layout.roof_material
    claimed = np.zeros_like(occupied)
    compounds = compound_window_ids(layout.features) if depths is not None else set()
    recesses, placements = {}, []
    applied, skipped = [], []
    for window in layout.features:
        record = {'name': window.id, 'view': window.view, 'proposed_wall': window.wall,
                  'photo_polygon': window.photo_outline_xy, 'clay_polygon': window.clay_outline_xy}
        try:
            if window.id in compounds:
                raise ValueError('photo_outline_contains_other_windows')
            wall, outline, cells, glass, method = place_projected_window(window, landmarks, walls, visible, support,
                                                                       solid_glass=solid_glass)
            if depths is not None and method == 'clay_outline':
                surface = walls[wall]
                face_ids, faces = visible[window.view]
                if wall not in recesses:
                    recesses[wall] = recessed_wall_masks(surface, face_ids, faces, support[wall],
                                                         depths[surface.axis][surface.side])
                recess = extend_to_recess(outline, recesses[wall])
                if recess is not None:
                    cells, glass = window_mask_cells(recess, face_ids, faces, support[wall], thin_glazing=True,
                                                     solid_glass=solid_glass)
                    outline, method = projected_mask_outline(recess), 'clay_recess'
                    record['proposed_clay_polygon'] = window.clay_outline_xy
        except ValueError as exc:
            skipped.append({**record, 'reason': str(exc)})
            continue
        placements.append((ProjectedPlacement(window, wall, outline, cells, glass, method), record))
    candidates = [placement for placement, _ in placements]
    candidates, row_reports, rejected_rows = separate_window_rows(candidates, rows, walls)
    eligible = [index for index in range(len(candidates)) if index not in rejected_rows]
    disputed = ({eligible[i] for i in disputed_placements([candidates[j] for j in eligible])}
                if depths is not None else set())
    for index, (placement, (_, record)) in enumerate(zip(candidates, placements)):
        if index in rejected_rows:
            skipped.append({**record, 'reason': 'row_windows_inseparable'})
            continue
        if index in disputed:
            skipped.append({**record, 'reason': 'disputed_clay_opening'})
            continue
        cells, glass = placement.cells, placement.glass
        shared = claimed[tuple(cells.T)]
        if (shared & (glass | (result[tuple(cells.T)] == 'glass'))).any():
            skipped.append({**record, 'reason': 'window_overlaps_another'})
            continue
        cells, glass = cells[~shared], glass[~shared]
        frame = None
        if not solid_glass:
            try:
                rgb = ImageColor.getrgb(placement.window.trim_color or '#24282c')[:3]
            except ValueError:
                rgb = (36, 40, 44)
            frame = str(match_colors(np.asarray([rgb], dtype=np.uint8))[0])
        result[tuple(cells.T)] = 'glass' if solid_glass else np.where(glass, 'glass', frame)
        claimed[tuple(cells.T)] = True
        applied.append({**record, 'wall': placement.wall, 'method': placement.method, 'frame_material': frame,
                        'clay_polygon': np.rint(placement.outline * 1000).astype(int).tolist(),
                        'glass_blocks': int(glass.sum()), 'frame_blocks': int((~glass).sum())})
    report = {'applied': applied, 'skipped': skipped, 'wall_matches': len(placements)}
    if texture is not None:
        original = occupied if original is None else original
        wall_materials = [layout.wall_material, *(wall.material for wall in layout.walls)]
        for item in skipped:
            if item['reason'] not in {'no_matching_visible_wall', 'ambiguous_visible_wall'}:
                continue
            outline = valid_outline(item['clay_polygon'])
            cells = window_texture_cells(outline, *visible[item['view']])
            count = retain_window_texture(result, texture, original, claimed, cells, wall_materials)
            if count:
                item['preserved_texture_blocks'] = count
    if row_reports:
        applied_ids = {item['name'] for item in applied}
        for row in row_reports:
            row['applied_ids'] = [label for label in row['ordered_ids'] if label in applied_ids]
        report['rows'] = row_reports
    return result, report


def front_wall_panel(clay, wall, grid, number, visible):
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
    pixels = project(grid.world_points(points), clay_yaw(wall.view))
    ix = np.clip(np.rint(pixels[..., 0] * (source.shape[1] - 1) / RESOLUTION).astype(int), 0, source.shape[1] - 1)
    iy = np.clip(np.rint(pixels[..., 1] * (source.shape[0] - 1) / RESOLUTION).astype(int), 0, source.shape[0] - 1)
    ids, faces = visible
    sx, sy = np.clip(np.rint(pixels).astype(int), 0, RESOLUTION - 1).transpose(2, 0, 1)
    supported = wall_faces(wall, faces)[ids[sy, sx]] & ((pixels >= 0) & (pixels < RESOLUTION)).all(axis=-1)
    wall_image = source[iy, ix]
    wall_image[~supported] = wall_image[~supported] // 4 + 40
    left, top = 46, 30
    panel = Image.new('RGB', (w + left + 22, h + top + 28), '#192026')
    panel.paste(Image.fromarray(wall_image), (left, top))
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
        'Dimmed pixels in each grid show geometry outside the selected wall plane. Count the windows in each '
        'visible photo row and match them in left-to-right order on that wall. Keep windows on different floors separate. '
        'Return straight rectangular windows with bounds [left, bottom, right, top], in local wall units 0 to 1000. '
        'Read bounds from the axes on the individual W panel, with X increasing right and Y increasing upward. '
        'The bounds are local to each panel. Use outer frame bounds. Use rises_right or rises_left only '
        'for a real right triangle, according to which end of the diagonal is higher in the labeled view. '
        'The only allowed shape values are the exact strings rectangle, rises_left, and rises_right. '
        'Include only architectural window openings seen in the original photo. Set feature to window for glass. '
        'Exclude exterior entrance doors, joints, and openings visible only in Clay. '
        'Keep the entire continuous glass surface together even when furniture, curtains, or reflections are visible behind it. '
        'Indoor objects do not define separate window, frame, wall, or opaque-panel colors. '
        'Count a continuous frame as one opening, even when divided into two or more glass panes by narrow mullions. '
        'For a rectangular window, give glazing_bounds as the inner glass rectangle in the same wall coordinates. '
        'Use the full outer bounds for glazing only when the glazing is frameless. Use null if the inner bounds '
        'are unclear or the shape is triangular. Give frame_material as the visible frame finish from the block palette, '
        'or null if no frame is visible. '
        'Scan each visible facade for distinct frames, including small upper and side windows. '
        'Separate glazing only at visible structural divisions. Use opaque_panel for a permanent exterior solid section '
        'of a window assembly and give its finish as frame_material. Keep its bounds separate from the glazing. '
        'Use the same row integer only for side-by-side windows at the same sill and top in that wall grid. '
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
            visible = visible_face_ids(original, grid, clay_yaw(view))
            with Image.open(directory / 'clay' / f'view-{view:02d}.jpg') as clay:
                parts.append(image_part(wall_panel(clay, shown)))
                for number, wall in shown:
                    parts.append({'text': f'Wall W{number} grid alone. Read window bounds for wall {number} here.'})
                    parts.append(image_part(front_wall_panel(clay, wall, grid, number, visible)))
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


def read_photo_layout(response, walls):
    skipped = []
    layout = read_plan(response, PhotoLayout, context={'skipped_windows': skipped})
    by_wall = {}
    for description in layout.walls:
        if description.wall not in walls:
            skipped.extend({'wall': description.wall, 'name': window.name, 'shape': window.shape,
                            'reason': 'unknown_window_wall'} for window in description.windows)
        elif description.wall in by_wall:
            by_wall[description.wall].windows.extend(description.windows)
        else:
            by_wall[description.wall] = description
    for proposal in skipped:
        if proposal['wall'] in walls:
            proposal['view'] = walls[proposal['wall']].view
    return layout.model_copy(update={'walls': list(by_wall.values())}), skipped


def finish_photo_layout(directory, *, response_path=None, views=None, projected=False, facade=False,
                        regularize_posts=False, floor_plan=None):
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
    vertices, triangles, grid, original, depths, regions = load_grid(mesh, job['extent'], job['front_yaw'])
    if floor_plan is not None:
        floor_plan.validate_grid(original.shape)
    texture = draft_materials(mesh, grid)
    walls, roofs = measured_walls(original, grid, views), roof_sections(original)
    if facade:
        projected = True
        apertures = through_apertures(original, depths)
        view_apertures = aperture_views(apertures, vertices, triangles, grid, views)
        inputs = review_inputs(directory, views, job['mesh_sha256'])
        pending = directory / 'facade-review-response.json'
    else:
        pending = directory / ('photo-clay-response.json' if projected else 'photo-layout-response.json')
    if response_path is not None or pending.is_file():
        saved = json.loads((response_path or pending).read_text(encoding='utf-8-sig'))
        if not isinstance(saved, dict):
            raise ValueError('저장된 Gemini 응답 형식이 올바르지 않습니다.')
        if 'response' in saved and saved.get('views') != views:
            raise ValueError('기존 Gemini 응답을 받은 Clay 시점으로 다시 실행해 주세요.')
        if facade and 'inputs' in saved and saved['inputs'] != inputs:
            raise ValueError('저장된 외벽 검토 응답과 사진·GLB·Clay가 일치하지 않습니다.')
        response = saved.get('response', saved)
        source = 'replay'
    else:
        if facade:
            response = request_facade_review(directory, views, walls, view_apertures)
        elif projected:
            response = request_projected_review(directory, views, walls, job['mesh_sha256'])
        else:
            response = request_photo_layout(directory, original, grid, views, walls, roofs, texture)
        source = 'api'
        with TemporaryDirectory(prefix='.photo-layout-response-', dir=directory) as work:
            saved = Path(work) / pending.name
            write_json(saved, {'views': views, 'response': response, **({'inputs': inputs} if facade else {})})
            saved.replace(pending)
    detection, joint_report, protected_air = None, None, None
    photo = directory / 'photo.jpg'
    if projected:
        invalid = []
        if facade:
            joint = read_plan(response, FacadeReview, context=invalid)
            features, openings, skipped, measured, protected_air = verify_facade_features(
                joint.features, apertures, view_apertures, walls, grid, original, depths)
            invalid.extend(item for item in skipped if item['kind'] == 'window')
            joint_report = {'confirmed_openings': openings, 'measured_through_openings': measured,
                            'unresolved': [item for item in skipped if item['kind'] != 'window'],
                            'protected_air_blocks': int(protected_air.sum())}
            layout = ProjectedPhotoLayout.model_validate(joint.model_dump(exclude={'features', 'rows'})
                                                         | {'features': features, 'roofs': []})
        elif 'photo_response' in response:
            inputs = review_inputs(directory, views, job['mesh_sha256'])
            merged, detection = merge_projected_review(response, inputs, walls, invalid)
            layout = ProjectedPhotoLayout.model_validate(merged)
        else:
            layout = read_plan(response, ProjectedPhotoLayout, context={'skipped_windows': invalid})
        wall_styles = {wall.wall: PhotoWall(wall=wall.wall, material=wall.material, windows=[])
                       for wall in layout.walls if wall.wall in walls}
        palette = PhotoLayout(wall_material=layout.wall_material, base_material=layout.base_material,
                              roof_material=layout.roof_material,
                              roofs=[roof for number, roof in {roof.roof: roof for roof in layout.roofs}.items()
                                     if 1 <= number <= len(roofs)], walls=list(wall_styles.values()))
        final, before_windows, _, _, report = apply_photo_layout(original, depths, regions, walls, roofs, palette,
                                                                align_walls=False, protected_air=protected_air,
                                                                floor_plan=floor_plan)
        colors, windows = paint_projected_windows(final, grid, before_windows, walls, layout,
                                                  depths=depths if facade or detection is not None else None,
                                                  solid_glass=facade, rows=joint.rows if facade else (),
                                                  original=original, texture=texture)
    else:
        layout, invalid = read_photo_layout(response, walls)
        final, before_windows, colors, windows, report = apply_photo_layout(original, depths, regions, walls, roofs,
                                                                           layout, texture=texture, floor_plan=floor_plan)
    floor_report = {'floor_correction': report.pop('floor_correction')} if floor_plan is not None else {}
    if facade:
        windows['photo_candidates'] = sum(feature.kind == 'window' for feature in joint.features)
    elif projected:
        windows['photo_candidates'] = len(layout.features)
    windows['views'] = views
    windows['skipped'][:0] = invalid
    preview = windows
    if joint_report is not None:
        confirmed = joint_report['confirmed_openings']
        annotated = {(item['view'], item['aperture']) for item in confirmed if 'aperture' in item}
        measured_previews = [
            {'view': view, 'clay_polygon': np.rint(projected_mask_outline(pixels) * 1000).astype(int).tolist()}
            for view, candidates in view_apertures.items() for index, pixels in candidates.items()
            if (view, index) not in annotated]
        preview = windows | {'openings': [*confirmed, *measured_previews],
                             'skipped': windows['skipped'] + joint_report['unresolved']}
    post_report = {}
    if regularize_posts:
        positions = (vertices @ grid.rotation - grid.minimum) * grid.scale
        final, post_report['posts'] = straighten_posts(final, original, positions, triangles,
                                                        protected=colors == 'glass')
    before, after = build_from_grid(original, texture), build_from_grid(final, colors)
    with TemporaryDirectory(prefix='.photo-layout-', dir=directory) as work:
        stage = Path(work) / 'result'
        stage.mkdir()
        copyfile(directory / 'photo.jpg', stage / 'photo.jpg')
        copytree(directory / 'clay', stage / 'clay')
        write_json(stage / 'blocks-before.json', before.as_dict())
        write_json(stage / 'blocks.json', after.as_dict())
        write_json(stage / 'gemini-response.json', response)
        if detection is not None:
            write_json(stage / 'photo-clay-source-response.json', response['photo_response'])
            write_json(stage / 'photo-clay-match-response.json', response['clay_response'])
            numbered_source(photo, {window.id: window for window in layout.features}).save(stage / 'photo-windows.jpg',
                                                                                         quality=94)
        write_json(stage / 'mesh-review.json', {
            **job, **post_report, **floor_report, 'format': REVIEW_FORMAT, 'photo': 'photo.jpg', 'size': grid.size.tolist(),
            'before_count': len(before.blocks), 'after_count': len(after.blocks),
            'gemini': {'source': source, **report}, 'windows': windows,
            'photo_layout': layout.model_dump(mode='json'),
            **({'window_review': detection} if detection is not None else {}),
            **({'facade_review': joint_report} if joint_report is not None else {}),
            'correction': {'added': int(np.count_nonzero(final & ~original)),
                           'removed': int(np.count_nonzero(original & ~final))},
        })
        window_preview(directory / 'photo.jpg', directory / 'clay', final, grid, before_windows, colors,
                       preview).save(stage / 'windows-preview.jpg', quality=94)
        stage.rename(out)
    if joint_report is not None:
        print(f'사진·Clay 공동 검토 - 창문 {len(windows["applied"])}개, 관통부 '
              f'{len(joint_report["measured_through_openings"])}개 보호, {out}')
    else:
        print(f'사진 기준 배치 - 창문 {len(windows["applied"])}개 적용, {len(windows["skipped"])}개 보류, {out}')
