"""Normalize illumination on continuous GLB surfaces."""
from collections import Counter

import numpy as np

from .orthographic import CELL_PIXELS, FACADES, FACES
from .surfaces import neighboring_cells
from .textures import lab_colors, match_lab, material_grid
from .wall_atlas import visible_plane_patches


def continuous_color_groups(colors, relief, mask):
    pending = set(map(tuple, np.argwhere(mask).tolist()))
    while pending:
        first = pending.pop()
        group = [first]
        for point in group:
            for neighbor in neighboring_cells(point):
                if neighbor not in pending:
                    continue
                delta = colors[point] - colors[neighbor]
                if (abs(delta[0]) <= 16 and np.linalg.norm(delta[1:]) <= 10
                        and abs(relief[point] - relief[neighbor]) <= .6):
                    pending.remove(neighbor)
                    group.append(neighbor)
        yield np.array(group)


def wall_texture_pattern(image, shape):
    """Compare fine texture after dividing out the local brightness of each block."""
    height, width = shape
    gray = np.asarray(image.convert('L'), dtype=np.float32)
    cells = gray.reshape(height, CELL_PIXELS, width, CELL_PIXELS).transpose(0, 2, 1, 3)
    horizontal = np.abs(np.diff(cells, axis=3)).mean(axis=(2, 3))
    vertical = np.abs(np.diff(cells, axis=2)).mean(axis=(2, 3))
    return np.stack((horizontal, vertical), axis=-1) / np.maximum(cells.mean(axis=(2, 3))[..., None], 16.)


def matching_pattern(pairs, index, other):
    if pairs is None:
        return False
    a, b = pairs[[index, other]]
    strength = min(np.linalg.norm(a), np.linalg.norm(b))
    return strength >= .012 and np.linalg.norm(a-b) <= .55 * strength


def shaded_masonry_rows(group, samples, tone, pattern):
    lightness, red, yellow = tone
    if (pattern is None or len(group) < 30 or np.ptp(group, axis=0).min() < 4
            or lightness >= 24 or red < 4 or not 0 <= yellow <= red - 4
            or not .025 <= np.linalg.norm(pattern) <= .14):
        return None
    tint = samples[:, 1:]
    red_pixels = (tint[:, 0] >= 3) & (tint[:, 0] - tint[:, 1] >= 3)
    if red_pixels.mean() < .55:
        return None
    counts = np.bincount(group[:, 0])
    red_counts = np.bincount(group[red_pixels, 0], minlength=len(counts))
    rows = np.flatnonzero((counts >= 3) & (red_counts >= .4 * counts))
    # Crop the color transfer to the band with evidence so the roof and base keep their own colors.
    return (int(rows[0]), int(rows[-1])) if rows.size else None


def shadow_target(relief, groups, index, labels, low, high, tones, patterns):
    group = groups[index]
    edge = bool(((group == low) | (group == high)).any())
    if len(group) < 6 or (not edge and patterns is None):
        return None
    tint = tones[index, 1:]
    hue_strength = np.linalg.norm(tint)
    fill = len(group) / np.prod(np.ptp(group, axis=0) + 1)
    neighbors = Counter()
    for row, col in group:
        for y, x in neighboring_cells((row, col)):
            if not (0 <= y < labels.shape[0] and 0 <= x < labels.shape[1]):
                continue
            other = labels[y, x]
            if other != index and other >= 0 and abs(relief[y, x] - relief[row, col]) <= .28:
                neighbors[other] += 1
    for other, count in neighbors.most_common():
        if count < 4 or len(groups[other]) < max(6, .35 * len(group)):
            continue
        lighter = tones[other]
        gap = lighter[0] - tones[index, 0]
        if not 9 <= gap <= 52:
            continue
        light_tint = np.linalg.norm(lighter[1:])
        neutral = hue_strength <= 6 and light_tint <= 7 and fill <= .85
        same_hue = (min(hue_strength, light_tint) >= 4 and hue_strength <= light_tint + 5
                    and np.dot(tint, lighter[1:]) >= .94 * hue_strength * light_tint
                    and abs(light_tint - hue_strength) <= 18)
        if (neutral or same_hue) and (edge or matching_pattern(patterns, index, other)):
            return other
    return None


def normalize_plane(colors, depth, eligible, palette, *, wall, texture_pattern=None):
    """Choose one material inside each connected area with weak color boundaries."""
    points = np.argwhere(eligible)
    if len(points) < 6:
        return
    design = np.column_stack((points, np.ones(len(points))))
    measured = depth[eligible]
    plane = np.linalg.lstsq(design, measured, rcond=None)[0]
    relief = np.zeros_like(depth)
    relief[eligible] = measured - design @ plane
    groups = list(continuous_color_groups(colors, relief, eligible))
    shaded = {}
    patterns = (np.stack([np.median(texture_pattern[tuple(group.T)], axis=0) for group in groups])
                if wall and texture_pattern is not None else None)
    if wall and len(groups) > 1:
        labels = np.full(eligible.shape, -1, dtype=int)
        for index, group in enumerate(groups):
            labels[tuple(group.T)] = index
        low, high = points.min(axis=0), points.max(axis=0)
        tones = np.stack([np.median(colors[tuple(group.T)], axis=0) for group in groups])
        for index in range(len(groups)):
            anchor = shadow_target(relief, groups, index, labels, low, high, tones, patterns)
            if anchor is not None:
                shaded[index] = anchor
    for index, group in enumerate(groups):
        if len(group) < 6:
            continue
        anchor = index
        while anchor in shaded:
            anchor = shaded[anchor]
        samples = colors[tuple(groups[anchor].T)]
        representative = np.median(samples, axis=0)
        representative[0] = np.percentile(samples[:, 0], 65)
        differences = colors[tuple(group.T)] - representative
        # A chain of small changes can still reach a strongly contrasting feature.
        lightness = np.abs(differences[:, 0])
        chroma = np.linalg.norm(differences[:, 1:], axis=1)
        close = (lightness <= 24) & (chroma <= 12) & ((lightness < 18) | (chroma < 7))
        if wall:
            shade = differences[:, 0] < 0
            close |= shade & (lightness <= 52) & (chroma <= (19 if anchor != index else 6))
        material = match_lab(palette, representative[None])[0]
        _, red, yellow = representative
        # Give a red wall's hue priority when shadow makes it closer to black or dark wood.
        if wall and material in ('black_concrete', 'deepslate_tiles', 'dark_oak_planks'):
            pattern = patterns[anchor] if patterns is not None else None
            if red >= 6 and 0 <= yellow <= red - 3:
                material = 'bricks'
            elif band := shaded_masonry_rows(groups[anchor], samples, representative, pattern):
                in_band = (group[:, 0] >= band[0]) & (group[:, 0] <= band[1])
                if (brick_cells := group[close & in_band]).size:
                    yield brick_cells, 'bricks'
                close &= ~in_band
        if close.any():
            yield group[close], material


def clean_texture(occupied, depths, sampled, *, protected=None, facade_textures=None):
    indices, rgb = sampled
    palette, lab = lab_colors(rgb)
    original = material_grid(occupied.shape, indices, match_lab(palette, lab))
    if not len(indices):
        return original, original, {}
    sampled_cells = np.zeros(occupied.shape, dtype=bool)
    sampled_cells.flat[indices] = True
    colors = np.zeros((*occupied.shape, 3))
    colors.reshape(-1, 3)[indices] = lab
    result = original.copy()
    claimed = np.zeros_like(occupied) if protected is None else protected.copy()
    changed = {'upper': 0, 'walls': 0}
    for direction in ('top', *FACADES):
        face = FACES[direction]
        depth = face.screen(depths[face.axis][int(face.high)])
        key = 'upper' if direction == 'top' else 'walls'
        texture = (facade_textures or {}).get(direction)
        patterns = wall_texture_pattern(texture, depth.shape) if texture is not None else None
        for mask, cells in visible_plane_patches(occupied, depths, face):
            cell_lookup = np.zeros((*mask.shape, 3), dtype=int)
            cell_lookup[mask] = cells
            use = sampled_cells[tuple(cells.T)] & ~claimed[tuple(cells.T)]
            eligible = np.zeros_like(mask)
            eligible[mask] = use & np.isfinite(depth[mask])
            plane_colors = np.zeros((*mask.shape, 3))
            plane_colors[eligible] = colors[tuple(cell_lookup[eligible].T)]
            for pixels, name in normalize_plane(plane_colors, depth, eligible, palette, wall=direction != 'top',
                                                texture_pattern=patterns):
                coordinates = tuple(cell_lookup[tuple(pixels.T)].T)
                changed[key] += int(np.count_nonzero(original[coordinates] != name))
                result[coordinates] = name
                claimed[coordinates] = True
    if not any(changed.values()):
        return original, original, {}
    return original, result, changed
