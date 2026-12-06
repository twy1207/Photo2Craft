"""Refine supported corners and roof edges on the block grid."""
from collections import Counter
from dataclasses import dataclass
from itertools import combinations

import numpy as np

from .feature_review import protect_through_air, through_apertures
from .orthographic import FACADES, FACES
from .topology import keeps_connections, neighbors
from .wall_atlas import visible_plane_patches


@dataclass(frozen=True)
class Plane:
    direction: str
    normal: np.ndarray
    offset: float
    samples: np.ndarray


@dataclass(frozen=True)
class Edge:
    planes: tuple[Plane, Plane]
    axis: int
    cells: np.ndarray


def observed_planes(draft, depths):
    for direction in ('top', *FACADES):
        face = FACES[direction]
        axes = [axis for axis in range(3) if axis != face.axis]
        depth = face.screen(depths[face.axis][int(face.high)])
        for mask, cells in visible_plane_patches(draft, depths, face):
            samples = cells + .5
            samples[:, face.axis] = depth[mask]
            design = np.column_stack((samples[:, axes], np.ones(len(samples))))
            measured = samples[:, face.axis]
            fit = np.linalg.lstsq(design, measured, rcond=None)[0]
            inliers = np.abs(design @ fit - measured) <= .5
            if inliers.sum() < 15 or inliers.mean() < .75:
                continue
            fit = np.linalg.lstsq(design[inliers], measured[inliers], rcond=None)[0]
            normal = np.ones(3)
            normal[axes] = -fit[:2]
            scale = (1 if face.high else -1) / np.linalg.norm(normal)
            yield Plane(direction, normal * scale, float(fit[-1] * scale), samples[inliers])


def support_along_edge(plane, other, anchor, tangent, axis):
    delta = plane.samples - anchor
    distance = np.linalg.norm(delta - np.outer(delta @ tangent, tangent), axis=1)
    near = distance <= 2.8
    inside = plane.samples @ other.normal <= other.offset + .45
    supported = near & inside
    # Both adjacent patches must approach the same convex edge.
    if not near.any() or supported.sum() < .8 * near.sum():
        return np.empty(0, dtype=int)
    return np.unique(np.floor(plane.samples[supported, axis]).astype(int))


def observed_edges(draft, depths):
    edges = []
    for first, second in combinations(observed_planes(draft, depths), 2):
        tangent = np.cross(first.normal, second.normal)
        length = np.linalg.norm(tangent)
        if length < .5:
            continue
        tangent /= length
        axis = int(np.argmax(np.abs(tangent)))
        equations = np.stack((first.normal, second.normal, tangent))
        anchor = np.linalg.solve(equations, [first.offset, second.offset, 0])
        common = np.intersect1d(support_along_edge(first, second, anchor, tangent, axis),
                                support_along_edge(second, first, anchor, tangent, axis))
        # Sample the edge just inside both planes to handle exact grid boundaries.
        inside = np.linalg.solve(equations, [first.offset - .03, second.offset - .03, 0])
        for run in np.split(common, np.flatnonzero(np.diff(common) > 1) + 1):
            if len(run) < 6:
                continue
            trace = inside + np.outer((run + .5 - inside[axis]) / tangent[axis], tangent)
            for other in (index for index in range(3) if index != axis):
                if np.ptp(trace[:, other]) <= .45:
                    trace[:, other] = np.median(trace[:, other])
            cells = np.floor(trace).astype(int)
            cells = cells[((cells >= 0) & (cells < draft.shape)).all(axis=1)]
            if len(cells) >= 6:
                edges.append(Edge((first, second), axis, cells))
    return sorted(edges, key=lambda edge: -len(edge.cells))


def projection_matches(occupied, candidate, depths):
    for axis, sides in depths.items():
        target = np.isfinite(sides[0])
        before = occupied.any(axis=axis)
        after = candidate.any(axis=axis)
        if np.any(target & before & ~after) or np.any(after & ~target & ~before):
            return False
    return True


def nearby_material(point, blocks):
    nearby = [blocks[cell] for cell in neighbors(point) if cell in blocks]
    counts = Counter(nearby)
    if counts:
        name, votes = counts.most_common(1)[0]
        if votes >= 2 and votes * 3 >= len(nearby) * 2 and name.removeprefix('minecraft:') not in ('glass', 'oak_leaves'):
            return name
    return None


def proposed_changes(edge, occupied, blocks, draft, protected_air, protected_blocks):
    additions, removals = {}, set()
    silhouette_axes = [index for index in range(3) if index != edge.axis]
    offsets = np.zeros((9, 3), dtype=int)
    offsets[:, silhouette_axes] = np.array([(a, b) for a in (-1, 0, 1) for b in (-1, 0, 1)])
    required = set(map(tuple, edge.cells.tolist()))
    for cell in required:
        if cell[1] <= 1 or cell in blocks or not draft[cell] or protected_air[cell] or protected_blocks[cell]:
            continue
        if material := nearby_material(cell, blocks):
            additions[cell] = material
    collar = (edge.cells[:, None] + offsets).reshape(-1, 3)
    collar = collar[((collar >= 0) & (collar < occupied.shape)).all(axis=1)]
    # Trim only cells outside an observed plane, next to the supported edge.
    outside = np.logical_or.reduce([
        (collar + .5) @ plane.normal > plane.offset + .54 for plane in edge.planes
    ])
    for cell in set(map(tuple, collar[outside].tolist())) - required:
        if cell[1] > 1 and cell in blocks and not protected_blocks[cell]:
            if nearby_material(cell, blocks) == blocks[cell]:
                removals.add(cell)
    return additions, removals


def refine_outline(draft, occupied, depths, blocks, *, protected=None):
    """Propose changes within one block of an edge supported by two GLB patches."""
    protected_air = np.zeros_like(occupied)
    apertures = through_apertures(draft, depths)
    protect_through_air(protected_air, apertures)
    protected_blocks = np.zeros_like(occupied) if protected is None else protected.copy()
    for cell, material in blocks.items():
        if material.removeprefix('minecraft:') in ('glass', 'oak_leaves'):
            for neighbor in (cell, *neighbors(cell)):
                if all(0 <= value < limit for value, limit in zip(neighbor, occupied.shape)):
                    protected_blocks[neighbor] = True
    current, colors = occupied.copy(), blocks.copy()
    decisions, touched = [], set()
    for edge in observed_edges(draft, depths):
        added, removed = proposed_changes(edge, current, colors, draft, protected_air, protected_blocks)
        added = {cell: material for cell, material in added.items() if cell not in touched}
        removed -= touched
        record = {'faces': [plane.direction for plane in edge.planes], 'edge': edge.cells[[0, -1]].tolist()}
        for additions, removals in ((added, removed), (added, set()), ({}, removed)):
            if not additions and not removals:
                continue
            candidate = current.copy()
            for cell in additions:
                candidate[cell] = True
            for cell in removals:
                candidate[cell] = False
            if not projection_matches(current, candidate, depths):
                continue
            if not (keeps_connections(current, candidate) and keeps_connections(candidate, current)):
                continue
            colors.update(additions)
            for cell in removals:
                del colors[cell]
            current = candidate
            touched.update(additions)
            touched.update(removals)
            record.update(added=sorted(additions), removed=sorted(removals))
            break
        else:
            record['held'] = 'silhouette_or_connectivity' if added or removed else 'no_supported_change'
        decisions.append(record)
    return colors, {'edges': decisions, 'protected_open_columns': sum(len(item.columns) for item in apertures)}
