"""Find short breaks in supported straight runs and repair reviewed gaps."""

from collections import Counter
from dataclasses import dataclass
from itertools import product

import numpy as np

from .topology import keeps_connections


ANCHOR_LENGTH = 3
MAX_GAP = 3
DIRECTIONS = ((1, 0), (0, 1), (1, 1), (1, -1))


@dataclass(frozen=True)
class EdgeGap:
    axis: int
    side: int
    step: tuple[int, int, int]
    cells: tuple[tuple[int, int, int], ...]
    material: str | None
    floor_edge: bool
    blocked: str | None


def gap_runs(volume):
    """Trace gaps in exterior rows with an unbroken line of backing blocks."""
    if len(volume) < 2:
        return
    nearest, backing = volume[:-1], volume[1:]
    outside = np.concatenate((np.ones_like(volume[:1]), ~volume[:-2]))
    exposed = backing & outside
    anchors, missing = exposed & nearest, exposed & ~nearest
    pad = ANCHOR_LENGTH + MAX_GAP - 1
    anchors = np.pad(anchors, ((0, 0), (pad, pad), (pad, pad)))
    missing = np.pad(missing, ((0, 0), (pad, pad), (pad, pad)))
    starts = np.argwhere(missing)
    if not len(starts):
        return
    for du, dv in DIRECTIONS:
        step = np.array([0, du, dv])
        left = starts[np.logical_and.reduce([anchors[tuple((starts - i * step).T)]
                                             for i in range(1, ANCHOR_LENGTH + 1)])]
        for size in range(1, MAX_GAP + 1):
            right = np.logical_and.reduce([anchors[tuple((left + i * step).T)]
                                           for i in range(size, size + ANCHOR_LENGTH)])
            for start in left[right] - [0, pad, pad]:
                yield start, size, step
            left = left[missing[tuple((left + size * step).T)]]


def meets_floor(volume, start, size, step):
    """Look for a level walkable deck just inside a horizontal edge."""
    depth, y, along = start
    if step[1] or depth + 4 > len(volume) or y > max(3, round(volume.shape[1] * .22)):
        return False
    across = slice(along - ANCHOR_LENGTH, along + size + ANCHOR_LENGTH)
    inside = volume[depth + 1:depth + 4, :, across]
    for level in range(y + 1, min(y + 4, volume.shape[1] - 2)):
        if inside[:, level].all() and (~inside[:, level + 1:level + 3].any(axis=1)).mean() >= .8:
            return True
    return False


def find_edge_gaps(occupied, blocks, protected_air):
    """Find axis-aligned and grid-diagonal runs in all exterior views."""
    found = {}
    for axis, side in product(range(3), range(2)):
        # For side views, keep height in the second coordinate regardless of façade orientation.
        tangents = (0, 2) if axis == 1 else (1, 2 - axis)
        order = (axis, *tangents)
        volume = occupied.transpose(order)
        original_order = np.argsort(order)
        if side:
            volume = volume[::-1]
        for start, size, local_step in gap_runs(volume):
            offsets = range(-ANCHOR_LENGTH, size + ANCHOR_LENGTH)
            run = np.array([start + index * local_step for index in offsets])
            if side:
                run[:, 0] = len(volume) - 1 - run[:, 0]
            run = run[:, original_order]
            line = tuple(map(tuple, run.tolist()))
            cells = line[ANCHOR_LENGTH:-ANCHOR_LENGTH]
            step = tuple((run[1] - run[0]).tolist())
            floor = axis != 1 and meets_floor(volume, start, size, local_step)
            left, right = (Counter(blocks[cell] for cell in anchor).most_common(1)[0]
                           for anchor in (line[:ANCHOR_LENGTH], line[-ANCHOR_LENGTH:]))
            material = left[0] if left[0] == right[0] and min(left[1], right[1]) >= 2 else None
            reason = None
            if protected_air[tuple(np.asarray(cells).T)].any():
                reason = 'protected_opening'
            elif not material or material == 'minecraft:glass' or any(blocks[cell] == 'minecraft:glass'
                                                                     for cell in line if cell in blocks):
                reason = 'ambiguous_material'
            gap = EdgeGap(axis, side, step, cells, material, floor, reason)
            key = tuple(sorted(cells))
            existing = found.get(key)
            if existing is None or (not gap.blocked, gap.floor_edge) > (not existing.blocked, existing.floor_edge):
                found[key] = gap
    return sorted(found.values(), key=lambda gap: (not gap.floor_edge, min(gap.cells), len(gap.cells)))


def apply_edge_gaps(occupied, gaps, selected):
    """Only extend the chosen existing surface, without changing any retained block."""
    if any(not 1 <= number <= len(gaps) for number in selected):
        raise ValueError('현재 결과의 직선 후보 번호를 지정해 주세요.')
    result = occupied.copy()
    materials = {}
    applied, skipped = [], []
    for number in sorted(set(selected)):
        gap = gaps[number - 1]
        if gap.blocked:
            skipped.append({'id': number, 'reason': gap.blocked})
            continue
        if any(cell in materials and materials[cell] != gap.material for cell in gap.cells):
            skipped.append({'id': number, 'reason': 'conflicting_material'})
            continue
        updated = result.copy()
        updated[tuple(np.asarray(gap.cells).T)] = True
        if not keeps_connections(result, updated):
            skipped.append({'id': number, 'reason': 'connectivity'})
            continue
        count = int((updated & ~result).sum())
        if count:
            applied.append({'id': number, 'added': count})
            materials.update(dict.fromkeys(gap.cells, gap.material))
            result = updated
    return materials, {'selected': sorted(set(selected)), 'applied': applied, 'skipped': skipped}
