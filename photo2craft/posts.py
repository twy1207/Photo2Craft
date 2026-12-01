"""Recover narrow, repeated vertical supports from a voxelized mesh."""

from dataclasses import dataclass

import numpy as np

from .topology import components, keeps_connections


@dataclass(frozen=True)
class Post:
    bottom: int
    top: int  # exclusive
    center: np.ndarray
    column: tuple[int, int]
    excess: np.ndarray


def compact_runs(draft):
    """Find stacked small cross-sections with at least one common column."""
    labels = np.zeros(draft.shape, dtype=int)
    sections = [None]
    for y in range(1, draft.shape[1] - 1):
        for part in components(draft[:, y:y+1, :]):
            if len(part) > 6:
                continue
            points = np.array(sorted(part))[:, [0, 2]]
            if np.ptp(points, axis=0).max() > 2:
                continue
            x, z = points.T
            labels[x, y, z] = len(sections)
            sections.append(points)

    runs = {}
    small = labels > 0
    for x, z in np.argwhere(small.sum(axis=1) >= 5):
        edges = np.flatnonzero(np.diff(small[x, :, z]))
        for first, last in edges.reshape(-1, 2) + 1:
            if last - first >= 5 and draft[x, first - 1, z] and draft[x, last, z]:
                key = (int(first), tuple(labels[x, first:last, z]))
                runs.setdefault(key, []).append((x, z))
    for (first, track), anchors in runs.items():
        yield first, [sections[label] for label in track], np.asarray(anchors)


def cross_section(triangles, y, low, high):
    """Measure the mesh itself between voxel boundaries at the given height."""
    start, end = triangles, np.roll(triangles, -1, axis=1)
    crosses = (start[..., 1] > y) != (end[..., 1] > y)
    start, end = start[crosses], end[crosses]
    fraction = (y - start[:, 1]) / (end[:, 1] - start[:, 1])
    points = (start + fraction[:, None] * (end - start))[:, [0, 2]]
    points = points[((low - 1e-7 <= points) & (points <= high + 1e-7)).all(axis=1)]
    if len(points) < 3 or np.linalg.matrix_rank(points - points[0], tol=1e-4) < 2:
        return None
    low, high = points.min(axis=0), points.max(axis=0)
    return (low + high) / 2, float((high - low).max())


def measure_post(bottom, sections, anchors, triangles, mesh_low, mesh_high):
    top = bottom + len(sections)
    footprint = np.concatenate(sections)
    low, high = footprint.min(axis=0), footprint.max(axis=0) + 1
    lower, upper = [low[0], bottom, low[1]], [high[0], top, high[1]]
    near = triangles[((mesh_high >= lower) & (mesh_low <= upper)).all(axis=1)]
    samples = [cross_section(near, y + .5, low, high) for y in range(bottom, top)]
    interior = samples[1:-1]
    if any(sample is None or sample[1] > 1 for sample in interior):
        return None
    narrow = np.array([sample[0] for sample in samples if sample is not None and sample[1] <= 1])
    if np.linalg.norm(narrow[:, None] - narrow, axis=-1).max() > .5:
        return None
    center = np.median([sample[0] for sample in interior], axis=0)
    offsets = anchors + .5 - center
    valid = (np.abs(offsets) <= .5 + 1e-7).all(axis=1)
    if not valid.any():
        return None
    axis = anchors[valid][np.linalg.norm(offsets[valid], axis=1).argmin()]

    excess = []
    for y, (points, sample) in enumerate(zip(sections, samples), bottom):
        # Wider ends may be real caps or bases. Keep them at their measured size.
        if sample is None or sample[1] > 1 or np.linalg.norm(sample[0] - center) > .5:
            continue
        x, z = points[(points != axis).any(axis=1)].T
        excess.extend(zip(x, np.full(len(x), y, dtype=int), z))
    return Post(bottom, top, center, tuple(map(int, axis)), np.array(excess, dtype=int).reshape(-1, 3))


def in_repeated_row(post, posts):
    peers = [other.center for other in posts if other is not post
             and abs(post.bottom - other.bottom) <= 1 and abs(post.top - other.top) <= 1]
    if len(peers) < 2:
        return False
    offsets = np.asarray(peers) - post.center
    distances = np.linalg.norm(offsets, axis=1)
    # A third post must be near the same line. The façade may be rotated in the grid.
    for line, distance in zip(offsets, distances):
        if distance < 2:
            continue
        perpendicular = np.abs(offsets @ [-line[1], line[0]]) / distance
        separate = np.linalg.norm(offsets - line, axis=1) >= 2
        if np.any((perpendicular <= .5) & separate & (distances >= 2)):
            return True
    return False


def straighten_posts(occupied, draft, positions, faces, *, protected=None):
    """Thin only mesh-backed posts that repeat along an axis and retain both attachments."""
    triangles = positions[faces]
    mesh_low, mesh_high = triangles.min(axis=1), triangles.max(axis=1)
    posts = [post for bottom, sections, anchors in compact_runs(draft)
             if (post := measure_post(bottom, sections, anchors, triangles, mesh_low, mesh_high)) is not None]

    candidate = occupied.copy()
    applied = []
    for post in posts:
        if not len(post.excess) or not in_repeated_row(post, posts):
            continue
        x, z = post.column
        if not occupied[x, post.bottom - 1:post.top + 1, z].all():
            continue
        cells = tuple(post.excess.T)
        if protected is not None and protected[cells].any():
            continue
        removed = int(candidate[cells].sum())
        if removed:
            candidate[cells] = False
            applied.append({'column': [x, z], 'bottom': post.bottom, 'top': post.top - 1, 'removed': removed})

    if applied and not keeps_connections(occupied, candidate):
        return occupied, {'applied': [], 'removed': 0, 'reason': 'connectivity'}
    return candidate, {'applied': applied, 'removed': sum(post['removed'] for post in applied)}
