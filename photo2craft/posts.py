"""Recover narrow, repeated vertical supports from a voxelized mesh."""

from dataclasses import dataclass
from itertools import combinations

import numpy as np

from .topology import components, keeps_connections


@dataclass(frozen=True)
class Post:
    bottom: int
    top: int  # exclusive
    center: np.ndarray
    column: tuple[int, int]
    excess: np.ndarray
    shaft: np.ndarray


def compact_runs(draft, *, minimum=5):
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
    for x, z in np.argwhere(small.sum(axis=1) >= minimum):
        edges = np.flatnonzero(np.diff(small[x, :, z]))
        for first, last in edges.reshape(-1, 2) + 1:
            if last - first >= minimum and draft[x, first - 1, z] and draft[x, last, z]:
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


def measure_post(bottom, sections, anchors, triangles, mesh_low, mesh_high, *, width=1., drift=.5):
    top = bottom + len(sections)
    footprint = np.concatenate(sections)
    low, high = footprint.min(axis=0), footprint.max(axis=0) + 1
    lower, upper = [low[0], bottom, low[1]], [high[0], top, high[1]]
    near = triangles[((mesh_high >= lower) & (mesh_low <= upper)).all(axis=1)]
    samples = [cross_section(near, y + .5, low, high) for y in range(bottom, top)]
    interior = samples[1:-1]
    if any(sample is None or sample[1] > width for sample in interior):
        return None
    narrow = np.array([sample[0] for sample in samples if sample is not None and sample[1] <= width])
    if np.linalg.norm(narrow[:, None] - narrow, axis=-1).max() > drift:
        return None
    center = np.median([sample[0] for sample in interior], axis=0)
    offsets = anchors + .5 - center
    valid = (np.abs(offsets) <= .5 + 1e-7).all(axis=1)
    if not valid.any():
        return None
    axis = anchors[valid][np.linalg.norm(offsets[valid], axis=1).argmin()]

    shaft = []
    for y, (points, sample) in enumerate(zip(sections, samples), bottom):
        # Wider ends may be real caps or bases. Keep them at their measured size.
        if sample is None or sample[1] > width or np.linalg.norm(sample[0] - center) > drift:
            continue
        x, z = points.T
        shaft.extend(zip(x, np.full(len(x), y, dtype=int), z))
    shaft = np.array(shaft, dtype=int).reshape(-1, 3)
    excess = shaft[(shaft[:, [0, 2]] != axis).any(axis=1)]
    return Post(bottom, top, center, tuple(map(int, axis)), excess, shaft)


def measured_posts(draft, positions, faces, *, extent=48):
    triangles = positions[faces]
    low, high = triangles.min(axis=1), triangles.max(axis=1)
    scale = extent / 48
    width = np.clip(scale, 1., 1.33)
    drift = max(.5, .5 * scale)
    for bottom, sections, anchors in compact_runs(draft, minimum=max(4, round(5 * scale))):
        if (post := measure_post(bottom, sections, anchors, triangles, low, high, width=width, drift=drift)) is not None:
            yield post


def repeated_post_rows(posts):
    """Find disjoint rows of at least three narrow supports at similar heights."""
    if len(posts) < 3:
        return []
    centers = np.array([post.center for post in posts])
    heights = np.array([(post.bottom, post.top) for post in posts])
    candidates = set()
    for first, second in combinations(range(len(posts)), 2):
        offset = centers - centers[first]
        line = offset[second]
        length = np.linalg.norm(line)
        if length < 2 or np.any(np.abs(heights[first] - heights[second]) > 1):
            continue
        side = np.abs(offset @ [-line[1], line[0]]) / length
        height = np.maximum(heights[first], heights[second]) - 1
        limit = np.minimum(heights[first], heights[second]) + 1
        similar = ((height <= heights) & (heights <= limit)).all(axis=1)
        indices = np.flatnonzero((side <= .5) & similar)
        if len(indices) >= 3 and np.ptp(heights[indices], axis=0).max() <= 1:
            along = np.sort(offset[indices] @ (line / length))
            if np.all(np.diff(along) >= 2):
                candidates.add(tuple(indices.tolist()))
    rows = []
    used = set()
    for indices in sorted(candidates, key=lambda row: (-len(row), row)):
        if used.isdisjoint(indices):
            rows.append(tuple(posts[index] for index in indices))
            used.update(indices)
    return rows


def straighten_posts(occupied, draft, positions, faces, *, protected=None):
    """Thin only mesh-backed posts that repeat along an axis and retain both attachments."""
    rows = repeated_post_rows(list(measured_posts(draft, positions, faces)))
    return thin_post_rows(occupied, rows, protected=protected)


def thin_post_rows(occupied, rows, *, protected=None):
    candidate = occupied.copy()
    applied = []
    for post in (post for row in rows for post in row):
        if not len(post.excess):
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
