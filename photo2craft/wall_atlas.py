"""Give visible GLB wall patches stable IDs in the block coordinate system."""
from collections import defaultdict
from dataclasses import dataclass
from heapq import heappop, heappush
from itertools import count

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .orthographic import CELL_PIXELS, FACADES, FACES, depth_image
from .surfaces import coherent_patches, exposed_levels, neighboring_cells, patch_fit, plane_samples

WALL_COLORS = ('#6bd6c9', '#f2b477', '#88baf9', '#ef9baf', '#bdc982', '#bcadfd')


@dataclass(frozen=True)
class WallPatch:
    number: int
    direction: str
    cells: np.ndarray
    mask: np.ndarray

    @property
    def label(self):
        return f'W{self.number}'

    @property
    def color(self):
        return WALL_COLORS[(self.number - 1) % len(WALL_COLORS)]

    @property
    def depth(self):
        return int(np.argmax(np.bincount(self.cells[:, FACES[self.direction].axis])))


def plane_seeds(raw, face, size):
    centers, fits = plane_samples(raw, face.axis, int(face.high), size, radius=1)
    seeds = []
    # Assign oblique walls to the view that faces them most directly.
    slope_limit = {0: np.nextafter(1., 0.), 1: 1.65, 2: 1}[face.axis]
    for group in coherent_patches(centers, fits):
        points = centers[group]
        if len(points) < 8 or min(np.ptp(points, axis=0)) < 1:
            continue
        plane = patch_fit(points, raw[tuple(points.T)], fits[group])
        if plane is not None and np.max(np.abs(plane[:2])) <= slope_limit:
            seeds.append((points, plane))
    return sorted(seeds, key=lambda seed: (-len(seed[0]), min(map(tuple, seed[0]))))


def grow_planes(raw, seeds):
    labels = np.zeros(raw.shape, dtype=np.int32)
    visited = np.zeros(raw.shape, dtype=bool)
    pending = []
    order = count()
    coordinates = np.moveaxis(np.indices(raw.shape), 0, -1)
    errors = [np.abs(raw - (coordinates @ plane[:2] + plane[2])) for _, plane in seeds]
    for number, (points, _) in enumerate(seeds, 1):
        for x, y in points:
            if errors[number - 1][x, y] <= .8:
                labels[x, y] = number
                heappush(pending, (0., next(order), number, int(x), int(y)))
    while pending:
        cost, _, number, x, y = heappop(pending)
        if visited[x, y] or labels[x, y] not in (0, number):
            continue
        visited[x, y] = True
        labels[x, y] = number
        error = errors[number - 1]
        for u, v in neighboring_cells((x, y)):
            if not (0 <= u < raw.shape[0] and 0 <= v < raw.shape[1]) or labels[u, v]:
                continue
            if error[u, v] > .8 or abs(raw[u, v] - raw[x, y]) > 1.05:
                continue
            distance = cost + 1 + error[u, v]
            if distance <= 7:
                heappush(pending, (distance, next(order), number, u, v))
    return labels


def same_wall_edge(left, right, plane, other, tolerance):
    if np.max(np.abs(plane[:2] - other[:2])) > .15:
        return False
    offsets = [(left[1:] & right[:-1]) | (left[:-1] & right[1:]),
               (left[:, 1:] & right[:, :-1]) | (left[:, :-1] & right[:, 1:])]
    common = np.concatenate([np.argwhere(mask) + .5 * np.eye(2)[axis]
                             for axis, mask in enumerate(offsets)])
    delta = plane - other
    return len(common) >= 2 and np.max(np.abs(common @ delta[:2] + delta[2])) <= tolerance


def join_touching_planes(labels, seeds, levels):
    masks = [labels == number for number in range(1, len(seeds) + 1)]
    depths = []
    for mask in masks:
        occupied = levels[mask & (levels >= 0)]
        depths.append(int(np.argmax(np.bincount(occupied))) if len(occupied) else -1)
    touching = []
    for left, right in ((labels[:-1], labels[1:]), (labels[:, :-1], labels[:, 1:])):
        edge = (left > 0) & (right > 0) & (left != right)
        touching.append(np.sort(np.column_stack((left[edge], right[edge])), axis=1) - 1)
    neighbors = [set() for _ in seeds]
    for index, other in np.unique(np.concatenate(touching), axis=0):
        tolerance = .75 if depths[index] == depths[other] else .5
        if same_wall_edge(masks[index], masks[other], seeds[index][1], seeds[other][1], tolerance):
            neighbors[index].add(other)
            neighbors[other].add(index)
    remaining = set(range(len(seeds)))
    for first in range(len(seeds)):
        if first not in remaining:
            continue
        pending = [first]
        remaining.remove(first)
        region = masks[first].copy()
        for index in pending:
            for other in sorted(neighbors[index] & remaining):
                pending.append(other)
                remaining.remove(other)
                region |= masks[other]
        yield region


def bridge_occluded_patches(regions, levels, high, *, max_gap=2):
    """Join similar-depth wall fragments separated by a narrow nearer object."""
    merged = []
    for region in regions:
        rows, cols = np.nonzero(region)
        depth = int(np.argmax(np.bincount(levels[region])))
        for index, previous in enumerate(merged):
            ys, xs = np.nonzero(previous)
            other_depth = int(np.argmax(np.bincount(levels[previous])))
            left, right = sorted(((int(cols.min()), int(cols.max())), (int(xs.min()), int(xs.max()))))
            gap = right[0] - left[1] - 1
            top, bottom = max(rows.min(), ys.min()), min(rows.max(), ys.max())
            row_overlap = bottom - top + 1
            if not (1 <= gap <= max_gap and row_overlap >= .65 * min(np.ptp(rows) + 1, np.ptp(ys) + 1)
                    and abs(depth - other_depth) <= 1):
                continue
            between = levels[top:bottom + 1, left[1] + 1:right[0]]
            sign = 1 if high else -1
            nearer = (between >= 0) & ((between - depth) * sign >= 1)
            if nearer.mean() >= .6:
                merged[index] = previous | region
                break
        else:
            merged.append(region)
    return merged


def visible_plane_patches(occupied, depths, face):
    raw = depths[face.axis][int(face.high)]
    raw_levels = exposed_levels(occupied, face.axis, int(face.high))
    levels = face.screen(raw_levels)
    seeds = plane_seeds(raw, face, occupied.shape)
    labelled = grow_planes(raw, seeds)
    masks = []
    for region in join_touching_planes(labelled, seeds, raw_levels):
        mask = face.screen(region) & (levels >= 0)
        rows, cols = np.nonzero(mask)
        if len(rows) >= 14 and min(np.ptp(rows), np.ptp(cols)) >= 2:
            masks.append(mask)
    if face.axis != 1:
        masks = bridge_occluded_patches(masks, levels, face.high)
    masks.sort(key=lambda mask: (-int(mask.sum()), tuple(np.argwhere(mask)[0])))
    for mask in masks:
        rows, cols = np.nonzero(mask)
        yield mask, face.cells(rows, cols, levels[rows, cols], occupied.shape)


def detect_walls(occupied, depths):
    walls = []
    for direction in FACADES:
        for mask, cells in visible_plane_patches(occupied, depths, FACES[direction]):
            walls.append(WallPatch(len(walls) + 1, direction, cells, mask))
    return walls


def view_wall_labels(occupied, walls, direction):
    face = FACES[direction]
    visible = face.visible_levels(occupied)
    rows, cols = np.nonzero(visible >= 0)
    samples = face.cells(rows, cols, visible[rows, cols], occupied.shape)
    by_cell = np.zeros(occupied.shape, dtype=np.int32)
    for wall in reversed(walls):
        if FACES[wall.direction].axis != face.axis:
            by_cell[tuple(wall.cells.T)] = wall.number
    labels = np.zeros(visible.shape, dtype=np.int32)
    labels[rows, cols] = by_cell[tuple(samples.T)]
    for wall in walls:
        if wall.direction == direction:
            labels[wall.mask] = wall.number
    return labels


def shared_edge_candidates(walls):
    """Find vertical runs where two walls on different axes touch in the grid."""
    edges = []
    sets = [set(map(tuple, wall.cells.tolist())) for wall in walls]
    offsets = ((0, 0), (-1, 0), (1, 0), (0, -1), (0, 1))
    for index, wall in enumerate(walls):
        for other in range(index):
            neighbor = walls[other]
            if FACES[wall.direction].axis == FACES[neighbor.direction].axis:
                continue
            contacts = defaultdict(set)
            for x, y, z in sets[index]:
                for dx, dz in offsets:
                    if (x + dx, y, z + dz) in sets[other]:
                        contacts[x + (dx + 1) / 2, z + (dz + 1) / 2].add(y)
            runs = []
            for (x, z), heights in contacts.items():
                heights = np.asarray(sorted(heights))
                for run in np.split(heights, np.flatnonzero(np.diff(heights) > 1) + 1):
                    if len(run) >= 4:
                        runs.append((len(run), x, z, int(run[0]), int(run[-1]) + 1))
            if runs:
                _, x, z, bottom, top = max(runs)
                edges.append({'walls': [neighbor.label, wall.label], 'from_xyz': [x, bottom, z],
                              'to_xyz': [x, top, z]})
    return edges


def tint_mask(image, mask, color, *, opacity=98):
    mask = mask.convert('L')
    interior = mask.filter(ImageFilter.MinFilter(5))
    alpha = np.where(np.asarray(mask) > 0, np.where(np.asarray(interior) > 0, opacity, 230), 0)
    image.paste(color, (0, 0, image.width, image.height), Image.fromarray(alpha.astype(np.uint8)))


def wall_tag(image, point, label, color):
    draw = ImageDraw.Draw(image)
    x, y = point
    left, top, right, bottom = draw.textbbox((x, y), label, anchor='mm')
    draw.rounded_rectangle((left - 3, top - 2, right + 3, bottom + 2), radius=3, fill='#182430', outline=color)
    draw.text(point, label, fill=color, anchor='mm')


def label_point(mask):
    rows, cols = np.nonzero(mask)
    closest = int(np.argmin((rows - np.median(rows))**2 + (cols - np.median(cols))**2))
    return int(cols[closest]), int(rows[closest])


def render_wall_map(image, labels, walls):
    for wall in walls:
        mask = labels == wall.number
        if not mask.any():
            continue
        enlarged = Image.fromarray(mask).resize(image.size, Image.Resampling.NEAREST)
        tint_mask(image, enlarged, wall.color)
    for wall in walls:
        mask = labels == wall.number
        if np.count_nonzero(mask) >= 4:
            x, y = label_point(mask)
            point = (x * CELL_PIXELS + CELL_PIXELS // 2, y * CELL_PIXELS + CELL_PIXELS // 2)
            wall_tag(image, point, wall.label, wall.color)
    return image


def save_wall_maps(directory, occupied, depths, walls):
    directory.mkdir()
    seen = {wall.number: {} for wall in walls}
    base = FACES['bottom'].visible_levels(occupied).T
    for name, face in FACES.items():
        labels = view_wall_labels(occupied, walls, name)
        ids, pixels = np.unique(labels[labels != 0], return_counts=True)
        for number, cells in zip(ids, pixels):
            seen[int(number)][name] = int(cells)
        depth = depths[face.axis][int(face.high)]
        image = depth_image(depth, face, occupied.shape)
        render_wall_map(image, labels, walls).save(directory / f'{name}.png')
    records = []
    for wall in walls:
        x, y, z = wall.cells.T
        underside = wall.cells[y == base[x, z]]
        records.append({'id': wall.label, 'direction': wall.direction, 'depth': wall.depth,
                        'bounds_min_xyz': wall.cells.min(axis=0).tolist(),
                        'bounds_max_xyz': wall.cells.max(axis=0).tolist(),
                        'visible_cells': seen[wall.number], 'underside_contacts_xyz': underside.tolist()})
    return records
