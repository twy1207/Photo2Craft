"""Transfer photographed window outlines onto visible voxel wall faces."""
from dataclasses import dataclass
from typing import Annotated

import numpy as np
from PIL import Image, ImageDraw, ImageOps
from pydantic import Field, StrictInt

from .clay import RESOLUTION, clay_yaw, project, projected_faces, raster_mask
from .model import Model
from .refine import numbered_view
from .topology import components

Coordinate = Annotated[StrictInt, Field(ge=0, le=1000)]
Point = tuple[Coordinate, Coordinate]
Quad = Annotated[list[Point], Field(min_length=4, max_length=4)]
Outline = Annotated[list[Point], Field(min_length=3, max_length=8)]


class WindowOutline(Model):
    name: str = Field(min_length=1, max_length=48)
    polygon: Outline
    crop_polygon: Outline | None = None


class FacadeWindows(Model):
    wall: Annotated[StrictInt, Field(ge=1)]
    photo_corners: Quad | None = None
    windows: list[WindowOutline] = Field(min_length=1, max_length=8)


@dataclass(frozen=True)
class Wall:
    view: int
    axis: int
    side: int
    level: int
    corners: np.ndarray
    bounds: tuple[int, int, int, int] | None = None
    reverse_u: bool = False

    def crop_bounds(self):
        return np.maximum(self.corners.min(axis=0) - .025, 0), np.minimum(self.corners.max(axis=0) + .025, 1)


def cross2(a, b):
    return a[..., 0] * b[..., 1] - a[..., 1] * b[..., 0]


def convex(points):
    edges = np.roll(points, -1, axis=0) - points
    turns = cross2(edges, np.roll(edges, -1, axis=0))
    return np.all(turns > 1e-6) or np.all(turns < -1e-6)


def valid_outline(coords):
    outline = np.asarray(coords, dtype=float) / 1000
    edges = np.roll(outline, -1, axis=0) - outline
    turns = cross2(edges, np.roll(edges, -1, axis=0))
    sides = cross2(edges[:, None], outline[None] - outline[:, None])
    # Extra points on a straight jamb are allowed. Backtracking is ambiguous.
    next_edges = np.roll(edges, -1, axis=0)
    if (len(np.unique(outline, axis=0)) != len(outline)
            or np.any((np.abs(turns) <= 1e-6) & ((edges * next_edges).sum(axis=1) <= 0))
            or not (np.any(turns > 1e-6) and np.all(sides >= -1e-6)
                    or np.any(turns < -1e-6) and np.all(sides <= 1e-6))):
        raise ValueError('invalid_window_outline')
    return outline


def within(points, quad, *, tolerance=.012):
    edges = np.roll(quad, -1, axis=0) - quad
    orientation = np.sign(cross2(edges[0], edges[1]))
    distances = orientation * cross2(edges[:, None], points - quad[:, None]) / np.linalg.norm(edges, axis=1)[:, None]
    return (distances >= -tolerance).all()


def wall_projection(source, target):
    if not convex(source) or not convex(target):
        raise ValueError('corners_not_convex')
    u, v = source.T
    x, y = target.T
    one, zero = np.ones(4), np.zeros(4)
    rows = np.vstack((np.column_stack((u, v, one, zero, zero, zero, -x * u, -x * v)),
                      np.column_stack((zero, zero, zero, u, v, one, -y * u, -y * v))))
    if np.linalg.cond(rows) > 1e5:
        raise ValueError('corners_nearly_collinear')
    return np.append(np.linalg.solve(rows, np.concatenate((x, y))), 1).reshape(3, 3)


def project_outline(points, transform):
    mapped = np.column_stack((points, np.ones(len(points)))) @ transform.T
    if np.any(np.abs(mapped[:, 2]) < 1e-6):
        raise ValueError('outline_outside_projection')
    return mapped[:, :2] / mapped[:, 2:]


def visible_face_ids(occupied, grid, yaw):
    records, corners, _ = projected_faces(occupied, grid, yaw)
    image = Image.new('I', (RESOLUTION, RESOLUTION))
    draw = ImageDraw.Draw(image)
    for index, polygon in enumerate(np.rint(corners).astype(int).tolist(), start=1):
        draw.polygon(list(map(tuple, polygon)), fill=index)
    return np.asarray(image), np.vstack((np.full((1, 5), -1, dtype=int), records))


def wall_faces(wall, faces):
    return ((faces[:, 0] == wall.axis) & (faces[:, 1] == wall.side)
            & (np.abs(faces[:, wall.axis + 2] - wall.level) <= 1))


def wall_corners(part, axis, side, level, grid, view):
    columns = sorted({u for u, _, _ in part})
    top = np.array([max(y for x, y, _ in part if x == u) + 1 for u in columns])
    bottom = np.array([min(y for x, y, _ in part if x == u) for u in columns])
    u = np.array(columns) + .5
    pairwise = u[:, None] - u
    pairs = pairwise > 2
    slope = np.median((top[:, None] - top)[pairs] / pairwise[pairs])
    intercept = np.median(top - slope * u)
    ends = np.array([columns[0], columns[-1] + 1])
    eaves = np.clip(ends * slope + intercept, top.min() - 1, top.max() + 1)
    base = np.percentile(bottom, 35)
    lateral = np.array([[ends[0], eaves[0]], [ends[1], eaves[1]], [ends[1], base], [ends[0], base]])
    points = np.zeros((4, 3))
    points[:, 1] = lateral[:, 1]
    points[:, 2 - axis] = lateral[:, 0]
    points[:, axis] = level + side
    screen = project(grid.world_points(points), clay_yaw(view)) / (RESOLUTION - 1)
    reverse_u = bool(screen[0, 0] > screen[1, 0])
    if reverse_u:
        screen = screen[[1, 0, 3, 2]]
    bounds = (int(ends[0]), int(ends[1]), int(round(base)), min(int(grid.size[1]), int(np.ceil(eaves.max()))))
    return screen, bounds, reverse_u


def candidate_walls(occupied, grid, view):
    ids, faces = visible_face_ids(occupied, grid, clay_yaw(view))
    weights = np.bincount(ids.ravel(), minlength=len(faces))
    candidates = []
    for axis in (0, 2):
        horizontal = 2 - axis
        for side in (0, 1):
            oriented = (faces[:, 0] == axis) & (faces[:, 1] == side) & (weights > 0)
            positions = faces[:, axis + 2]
            for level in np.unique(positions[oriented]):
                layer = oriented & (np.abs(positions - level) <= 1)
                face_numbers = np.flatnonzero(layer)
                cells = faces[layer][:, [horizontal + 2, 3]]
                mask = np.zeros((occupied.shape[horizontal], occupied.shape[1], 1), dtype=bool)
                mask[cells[:, 0], cells[:, 1], 0] = True
                for part in components(mask):
                    coords = tuple(zip(*part))
                    if (len(part) < 16 or max(coords[0]) - min(coords[0]) < 3
                            or max(coords[1]) - min(coords[1]) < 3):
                        continue
                    corners, bounds, reverse_u = wall_corners(part, axis, side, level, grid, view)
                    if not convex(corners):
                        continue
                    touches = np.array([(u, y, 0) in part for u, y in cells])
                    members = set(face_numbers[touches].tolist())
                    border = raster_mask([corners * (RESOLUTION - 1)])
                    coverage = np.isin(ids[border], list(members)).sum()
                    if coverage >= .55 * border.sum():
                        candidates.append((coverage, members, Wall(view, axis, side, int(level), corners, bounds, reverse_u)))
    chosen, used = [], []
    for _, members, wall in sorted(candidates, key=lambda item: -item[0]):
        if any(len(members & previous) >= .65 * min(len(members), len(previous)) for previous in used):
            continue
        chosen.append(wall)
        used.append(members)
        if len(chosen) == 5:
            break
    return chosen


def wall_panel(source, walls, *, annotated_only=False):
    size, header = 512, 24
    frame = Image.new('RGB', (2 * size, size + header), '#171b22')
    clay = source.convert('RGB').resize((size, size), Image.Resampling.LANCZOS)
    frame.paste(clay, (0, header))
    frame.paste(clay, (size, header))
    draw = ImageDraw.Draw(frame)
    draw.text((8, 5), 'Clay', fill='white')
    draw.text((size + 8, 5), 'Candidate walls and four matching landmarks', fill='white')
    colors = ('#00ffbb', '#ffca55', '#ff92df', '#83c9ff', '#fb8d77')
    for (number, wall), color in zip(walls, colors):
        vertices = [tuple(point) for point in wall.corners * size + (size, header)]
        draw.line([*vertices, vertices[0]], fill=color, width=2)
        for corner, (x, y) in enumerate(vertices, start=1):
            draw.ellipse((x - 3, y - 3, x + 3, y + 3), fill=color)
            draw.text((x + 3, y - 5), f'{number}.{corner}', fill=color, stroke_width=2, stroke_fill='black')
        x, y = np.mean(vertices, axis=0)
        draw.text((x, y), f'W{number}', fill=color, anchor='mm', stroke_width=2, stroke_fill='black')
    if annotated_only:
        return frame.crop((size, header, 2 * size, size + header))
    return frame


def wall_crop(source, wall):
    lower, upper = wall.crop_bounds()
    start, stop = lower * source.size, upper * source.size
    width, height = (stop - start).round().astype(int)
    factor = min(2, 640 / max(width, height))
    size = (max(1, round(width * factor)), max(1, round(height * factor)))
    return source.convert('RGB').transform(size, Image.Transform.EXTENT, (*start, *stop), Image.Resampling.BICUBIC)


def window_cells(outline, face_ids, faces, wall, *, thin_glazing=False, solid_glass=False):
    pixels = raster_mask([outline * (RESOLUTION - 1)])
    return window_mask_cells(pixels, face_ids, faces, wall, thin_glazing=thin_glazing, solid_glass=solid_glass)


def window_mask_cells(pixels, face_ids, faces, wall, *, thin_glazing=False, solid_glass=False):
    if pixels.sum() < 12:
        raise ValueError('window_too_small')
    if (pixels & wall[face_ids]).sum() < .65 * pixels.sum():
        raise ValueError('outline_leaves_wall')
    votes = np.bincount(face_ids[pixels], minlength=len(faces))
    face_pixels = np.bincount(face_ids.ravel(), minlength=len(faces))
    selected = faces[wall & (votes > 0) & (votes >= .35 * face_pixels)]
    if len(selected) < 3:
        raise ValueError('window_too_few_blocks')
    cells = selected[:, 2:]
    if solid_glass:
        return cells, np.ones(len(cells), dtype=bool)
    axis = selected[0, 0]
    lateral = np.delete(cells, axis, axis=1)
    footprint = set(map(tuple, lateral))
    neighbors = ((1, 0), (-1, 0), (0, 1), (0, -1))
    inner = {(u, v) for u, v in footprint
             if all((u + du, v + dv) in footprint for du, dv in neighbors)}
    if not inner:
        horizontal = 1 if axis == 0 else 0
        values = lateral[:, horizontal]
        inner = set(map(tuple, lateral[(values > values.min()) & (values < values.max())]))
        if thin_glazing and not inner:
            # At this resolution the two jambs would consume the entire opening.
            y = cells[:, 1]
            inner = set(map(tuple, lateral[(y > y.min()) & (y < y.max())]))
    glass = np.array([tuple(point) in inner for point in lateral], dtype=bool)
    if not glass.any():
        raise ValueError('window_no_glass_interior')
    return cells, glass


def window_texture_cells(outline, face_ids, faces):
    """Find the visible wall patch where an unresolved outline can keep its texture."""
    pixels = raster_mask([outline * (RESOLUTION - 1)])
    votes = np.bincount(face_ids[pixels], minlength=len(faces))
    vertical = np.flatnonzero(np.isin(faces[:, 0], (0, 2)) & (votes > 0))
    if not len(vertical):
        return faces[:0, 2:]
    directions = faces[vertical, :2]
    plane_keys = np.column_stack((directions, faces[vertical, directions[:, 0] + 2]))
    planes, inverse = np.unique(plane_keys, axis=0, return_inverse=True)
    axis, side, level = planes[np.bincount(inverse, weights=votes[vertical]).argmax()]
    wall = ((faces[:, 0] == axis) & (faces[:, 1] == side)
            & (np.abs(faces[:, axis + 2] - level) <= 1))
    if votes[wall].sum() < .7 * pixels.sum():
        return faces[:0, 2:]
    face_pixels = np.bincount(face_ids.ravel(), minlength=len(faces))
    return faces[wall & (votes > 0) & (votes >= .5 * face_pixels), 2:]


def recessed_wall_masks(wall, face_ids, faces, support, depth):
    """Project connected shallow recesses measured in the GLB onto the Clay image."""
    depth = (depth.T if wall.axis == 0 else depth) * (1 if wall.side else -1)
    lateral = faces[:, [4 - wall.axis, 3]]
    footprint = np.zeros_like(depth, dtype=bool)
    visible = np.bincount(face_ids.ravel(), minlength=len(faces)) > 0
    footprint[tuple(lateral[support & visible].T)] = True
    finite = footprint & np.isfinite(depth)
    if not finite.any():
        return []
    inset = np.median(depth[finite]) - depth
    recessed = finite & (inset >= .35) & (inset <= 1.5)
    openings = []
    for part in components(recessed[..., None]):
        if len(part) < 6:
            continue
        u, y, _ = zip(*part)
        patch = np.zeros_like(footprint)
        patch[u, y] = True
        pixels = (support & patch[tuple(lateral.T)])[face_ids]
        if pixels.any():
            openings.append(pixels)
    return openings


def extend_to_recess(outline, recesses):
    pixels = raster_mask([outline * (RESOLUTION - 1)])
    size = pixels.sum()
    matches = [recess for recess in recesses
               if (common := (pixels & recess).sum()) >= .33 * size and common >= .18 * recess.sum()]
    if len(matches) != 1:
        return None
    recess = matches[0]
    size_ratio = ((np.ptp(np.argwhere(pixels), axis=0) + 1)
                  / (np.ptp(np.argwhere(recess), axis=0) + 1))
    if .4 <= size_ratio.min() < .75 and size_ratio.max() <= 1.2:
        return recess
    return None


def projected_mask_outline(mask):
    rows = np.flatnonzero(mask.any(axis=1))
    span = mask[rows]
    left = span.argmax(axis=1)
    right = mask.shape[1] - 1 - span[:, ::-1].argmax(axis=1)
    return np.vstack((np.column_stack((left, rows)), np.column_stack((right[::-1], rows[::-1])))) / (RESOLUTION - 1)


def connected_wall_faces(wall, face_ids, faces, shape):
    """Extend the reference quadrilateral along the connected visible vertical wall."""
    horizontal = 2 - wall.axis
    columns = faces[:, horizontal + 2]
    vertical = faces[:, 3]
    depth = faces[:, wall.axis + 2]
    inset = wall.level - depth if wall.side else depth - wall.level
    left, right, _, _ = wall.bounds
    supported = ((faces[:, 0] == wall.axis) & (faces[:, 1] == wall.side)
                 & (inset >= -1) & (inset <= 2) & (left <= columns) & (columns < right))
    visible = np.bincount(face_ids.ravel(), minlength=len(faces)) > 0
    mask = np.zeros((shape[horizontal], shape[1], 1), dtype=bool)
    mask[columns[supported & visible], vertical[supported & visible], 0] = True
    seeds = raster_mask([wall.corners * (RESOLUTION - 1)])
    seed_faces = np.bincount(face_ids[seeds], minlength=len(faces))
    weights = np.zeros(mask.shape, dtype=int)
    np.add.at(weights, (columns[supported], vertical[supported], 0), seed_faces[supported])
    part = max(components(mask), key=lambda cells: sum(weights[cell] for cell in cells), default=set())
    mask[:] = False
    if any(weights[cell] for cell in part):
        mask[tuple(zip(*part))] = True
    return supported & mask[columns, vertical, 0]


def paint_windows(occupied, grid, materials, facades, walls):
    result = (materials.copy() if materials is not None
              else np.full(occupied.shape, 'white_concrete', dtype='<U19'))
    visible, claimed = {}, np.zeros_like(occupied)
    applied, skipped = [], []
    for facade in facades:
        placement = walls.get(facade.wall)
        source = np.asarray(facade.photo_corners) / 1000 if facade.photo_corners is not None else None
        try:
            if placement is None:
                raise ValueError('wall_not_supplied')
            view, target = placement.view, placement.corners
            if view not in visible:
                visible[view] = visible_face_ids(occupied, grid, clay_yaw(view))
            face_ids, faces = visible[view]
            wall = wall_faces(placement, faces)
        except ValueError as exc:
            skipped.extend({'name': window.name, 'wall': facade.wall, 'reason': str(exc)} for window in facade.windows)
            continue
        for window in facade.windows:
            record = {'name': window.name, 'view': view, 'wall': facade.wall, 'photo_polygon': window.polygon}
            try:
                outline = np.asarray(window.polygon) / 1000
                if not convex(outline):
                    raise ValueError('photo_outline_not_convex')
                if window.crop_polygon is not None:
                    lower, upper = placement.crop_bounds()
                    mapped = lower + np.asarray(window.crop_polygon) / 1000 * (upper - lower)
                    record['method'] = 'clay_crop'
                else:
                    if source is None or not convex(source) or not within(outline, source):
                        raise ValueError('photo_outline_leaves_wall')
                    mapped = project_outline(outline, wall_projection(source, target))
                    record['method'] = 'photo_projection'
                record['clay_polygon'] = np.rint(mapped * 1000).astype(int).tolist()
                if not convex(mapped) or not within(mapped, target):
                    raise ValueError('clay_outline_leaves_wall')
                cells, glass = window_cells(mapped, face_ids, faces, wall)
                existing = tuple(cells.T)
                overlap = claimed[existing]
                if (overlap & (glass | (result[existing] == 'glass'))).any():
                    raise ValueError('window_overlaps_another')
                # Neighboring windows can share a one-block frame at this resolution.
                key = tuple(cells[~overlap].T)
                glass = glass[~overlap]
            except ValueError as exc:
                skipped.append({**record, 'reason': str(exc)})
                continue
            result[key] = np.where(glass, 'glass', 'black_concrete')
            claimed[key] = True
            applied.append({**record, 'glass_blocks': int(glass.sum()), 'frame_blocks': int((~glass).sum())})
    return result, {'applied': applied, 'skipped': skipped}


def window_preview(photo, clay, occupied, grid, before, after, report):
    size, header = 360, 24
    records = [(item, '#00ffbd') for item in report['applied']] + [(item, '#ff9379') for item in report['skipped']]
    records.extend((item, '#67e8f9') for item in report.get('openings', []))
    available = report['views']
    view = max(available, key=lambda index: sum(item.get('view') == index for item, _ in records))
    result = Image.new('RGB', (size * 4, size + header), '#171b22')
    with Image.open(photo) as source:
        source = ImageOps.contain(source.convert('RGB'), (size, size))
        offset = ((size - source.width) // 2, header + (size - source.height) // 2)
        result.paste(source, offset)
    with Image.open(clay / f'view-{view:02d}.jpg') as source_clay:
        result.paste(source_clay.convert('RGB').resize((size, size)), (size, header))
    for column, materials in enumerate((before, after), 2):
        image, _ = numbered_view(occupied, [], grid, clay_yaw(view), materials=materials)
        result.paste(image.resize((size, size), Image.Resampling.NEAREST), (size * column, header))
    draw = ImageDraw.Draw(result)
    clay_label = f'Clay {view} | green window, cyan opening' if 'openings' in report else (
        f'Clay {view} | applied / skipped outlines')
    draft_labels = ('Before review', 'After review') if 'openings' in report else (
        'Before window transfer', 'After window transfer')
    for column, text in enumerate(('Source photo', clay_label, *draft_labels)):
        draw.text((size * column + 8, 5), text, fill='white')
    for item, color in records:
        if item.get('view') != view:
            continue
        if polygon := item.get('photo_polygon'):
            draw.polygon([(x * source.width / 1000 + offset[0], y * source.height / 1000 + offset[1])
                          for x, y in polygon], outline=color, width=2)
        if polygon := item.get('clay_polygon'):
            draw.polygon([(x * size / 1000 + size, y * size / 1000 + header) for x, y in polygon], outline=color, width=2)
    return result
