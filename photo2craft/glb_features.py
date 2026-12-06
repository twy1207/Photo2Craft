"""Find facade features in the visible texture and depth of one GLB."""
from dataclasses import dataclass

import numpy as np

from .glb_details import SurfaceDetail, sampled_door_tone, supported_detail_cells
from .glb_windows import GLBWindow, apply_glb_windows, wall_rim
from .orthographic import CELL_PIXELS, FACADES, FACES, mesh_texture_image
from .textures import lab_colors
from .topology import components


@dataclass(frozen=True)
class FacadeCandidate:
    bounds: tuple[int, int, int, int]
    score: float
    recess: float
    contrast: float
    lightness: float
    weakest_edge: float = 0.
    panel_lightness: float = 0.
    triangle: tuple = ()
    pane_cells: tuple = ()

    def outline(self, shape):
        y, x, bottom, right = self.bounds
        points = np.array(self.triangle or [[x, y], [right, y], [right, bottom], [x, bottom]])
        return np.rint(1000 * points / np.asarray(shape[::-1])).astype(int).tolist()


def facade_lab(image, shape):
    height, width = shape
    pixels = np.asarray(image).reshape(height, CELL_PIXELS, width, CELL_PIXELS, 3)
    rgb = np.rint(pixels.mean(axis=(1, 3))).astype(np.uint8)
    _, lab = lab_colors(rgb.reshape(-1, 3))
    return lab.reshape(height, width, 3)


def facade_colors(image, opacity, shape):
    height, width = shape
    opaque = opacity.reshape(height, CELL_PIXELS, width, CELL_PIXELS).mean(axis=(1, 3))
    return facade_lab(image, shape), opaque


def summed_area(values):
    return np.pad(values.cumsum(axis=0).cumsum(axis=1), ((1, 0), (1, 0), (0, 0)))


def area(table, y, x, end_y, end_x):
    return table[end_y, end_x] - table[end_y, x] - table[y, end_x] + table[y, x]


def rectangular_candidates(lab, depth, valid):
    """Match an inner patch to all four edges of a continuous wall."""
    height, width = depth.shape
    features = np.dstack((lab, np.where(valid, depth, 0), valid))
    integral = summed_area(features)
    best = []
    for rows in range(3, min(height - 2, 20) + 1):
        for cols in range(2, min(width - 2, 22, 5 * rows) + 1):
            if rows > 5 * cols:
                continue
            y, x = np.ogrid[1:height - rows, 1:width - cols]
            bottom, right = y + rows, x + cols
            middle = area(integral, y, x, bottom, right) / (rows * cols)
            outside = np.stack((area(integral, y-1, x, y, right) / cols,
                                area(integral, bottom, x, bottom+1, right) / cols,
                                area(integral, y, x-1, bottom, x) / rows,
                                area(integral, y, right, bottom, right+1) / rows))
            inside = np.stack((area(integral, y, x, y+1, right) / cols,
                               area(integral, bottom-1, x, bottom, right) / cols,
                               area(integral, y, x, bottom, x+1) / rows,
                               area(integral, y, right-1, bottom, right) / rows))
            wall = np.median(outside, axis=0)
            difference = middle[..., :3] - wall[..., :3]
            contrast = np.linalg.norm(difference, axis=-1)
            # The color boundary must face the same way on three or more sides.
            projected = np.sum((inside[..., :3] - outside[..., :3]) * difference[None], axis=-1)
            projected /= np.maximum(contrast, 1.)
            weakest = projected.min(axis=0)
            edge = np.sort(projected, axis=0)[1]
            recess = middle[..., 3] - wall[..., 3]
            usable = ((middle[..., 4] >= .92) & (outside[..., 4].min(axis=0) >= .83)
                      & (np.ptp(outside[..., 3], axis=0) <= .9)
                      & (recess >= -.12) & (recess <= 1.6) & (contrast >= 13) & (edge >= 6))
            score = edge + .3 * contrast + 9 * np.clip(recess, 0, .7) + .2 * np.clip(weakest, 0, 15)
            rr, cc = np.nonzero(usable)
            for r, c in zip(rr, cc):
                best.append(FacadeCandidate((int(r+1), int(c+1), int(r+1+rows), int(c+1+cols)),
                                            float(score[r, c]), float(recess[r, c]), float(contrast[r, c]),
                                            float(difference[r, c, 0]), float(weakest[r, c]),
                                            float(middle[r, c, 0])))
    return best


def overlaps(candidate, selected):
    y, x, bottom, right = candidate.bounds
    sy, sx, sbottom, sright = selected.bounds
    overlap = max(0, min(bottom, sbottom) - max(y, sy)) * max(0, min(right, sright) - max(x, sx))
    return overlap > .25 * min((bottom-y) * (right-x), (sbottom-sy) * (sright-sx))


def near_ground(candidate, depths, visible):
    y, x, bottom, right = candidate.bounds
    height = len(depths)
    if bottom < .84 * height or (bottom-y) < 1.15 * (right-x):
        return False
    pane_depth = np.median(depths[y:bottom, x:right])
    below = visible[bottom:, x:right] & (np.abs(depths[bottom:, x:right] - pane_depth) <= 1.)
    depth_rows = np.flatnonzero(below.mean(axis=1) >= .5)
    return not len(depth_rows) or depth_rows[-1] < max(2., .055 * height)


def triangular_pane(points, bounds):
    y, x, bottom, right = bounds
    if min(bottom-y, right-x) < 3 or len(points) < .38 * (bottom-y) * (right-x):
        return ()
    sections = [points[points[:, 0] == row, 1] for row in range(y, bottom)]
    widths = np.array([len(section) for section in sections])
    if (widths == 0).any() or any(np.ptp(section) + 1 != len(section) for section in sections):
        return ()
    ends = np.array([(section.min(), section.max() + 1) for section in sections])
    stable = np.flatnonzero(np.ptp(ends, axis=0) <= 1)
    if len(stable) != 1:
        return ()
    wide_at_bottom = widths[-1] > widths[0]
    trend = widths if wide_at_bottom else widths[::-1]
    expected = np.linspace(trend[0], trend[-1], len(trend))
    if trend[0] > .55 * trend[-1] or np.any(np.diff(trend) < -1) or np.max(np.abs(expected - trend)) > 1.5:
        return ()
    stem = (x, right)[stable[0]]
    tip, base = (y, bottom) if wide_at_bottom else (bottom, y)
    return ((int(stem), int(tip)), (int(right), int(base)), (int(x), int(base)))


def transparent_windows(opacity, lightness, depth, visible):
    """Keep an enclosed transparent pane as one candidate, including low-contrast sections."""
    transparent = (opacity < .5) & visible
    # A narrow glazed frame can divide one pane in the texture. Keep bright wall piers separate.
    between = visible[:, 1:-1] & (lightness[:, 1:-1] < 33)
    same_depth = (np.abs(np.where(visible, depth, 0)[:, :-2] - np.where(visible, depth, 0)[:, 2:]) <= .45)
    transparent[:, 1:-1] |= transparent[:, :-2] & transparent[:, 2:] & between & same_depth
    height, width = depth.shape
    detected = []
    for part in components(transparent[..., None]):
        if len(part) < 4:
            continue
        points = np.array(sorted(part))[:, :2]
        y, x = points.min(axis=0)
        bottom, right = points.max(axis=0) + 1
        bounds = (int(y), int(x), int(bottom), int(right))
        if not (0 < y < bottom < height and 0 < x < right < width) or min(bottom-y, right-x) < 2:
            continue
        triangle = ()
        if len(part) < .72 * (bottom-y) * (right-x):
            triangle = triangular_pane(points, bounds)
            if not triangle:
                continue
            mask = np.zeros_like(visible)
            mask[tuple(points.T)] = True
            border = depth[wall_rim(mask)]
        else:
            border = np.concatenate((depth[y-1, x:right], depth[bottom, x:right],
                                     depth[y:bottom, x-1], depth[y:bottom, right]))
        finite = border[np.isfinite(border)]
        if len(finite) < .85 * len(border):
            continue
        setback = float(np.median(depth[tuple(points.T)]) - np.median(finite))
        if not -.12 <= setback <= 1.6:
            continue
        detected.append(FacadeCandidate(bounds, 100., setback, 0., 0., triangle=triangle,
                                        pane_cells=tuple(map(tuple, points.tolist())) if triangle else ()))
    return detected


def inspect_facades(model, positions, occupied, depths, *, panes_only=False):
    """Locate candidates before material cleanup can remove their color boundaries."""
    protected = np.zeros_like(occupied)
    records = []
    textures = {}
    for direction in FACADES:
        face = FACES[direction]
        projection = mesh_texture_image(model, positions, np.asarray(occupied.shape), face, include_opacity=True)
        if projection is None:
            break
        texture, alpha = projection
        measured = face.screen(depths[face.axis][int(face.high)])
        levels = face.visible_levels(occupied)
        lab, opacity = facade_colors(texture, alpha, measured.shape)
        signed = -measured if face.high else measured
        visible = np.isfinite(measured) & (levels >= 0)
        if not visible.any():
            continue
        textures[direction] = projection
        chosen = []
        wall_records = []
        panes = transparent_windows(opacity, lab[..., 0], signed, visible)
        candidates = panes if panes_only else panes + rectangular_candidates(lab, signed, visible)
        for candidate in sorted(candidates, key=lambda item: (item in panes, item.score), reverse=True):
            if any(overlaps(candidate, earlier) for earlier in chosen):
                continue
            chosen.append(candidate)
            y, x, bottom, right = candidate.bounds
            rows, cols = np.nonzero(visible[y:bottom, x:right])
            rows, cols = rows + y, cols + x
            transparent = float(opacity[y:bottom, x:right].mean()) < .45
            near_floor = bottom >= .9 * measured.shape[0] and candidate.recess >= .14
            is_door = (candidate not in panes and not transparent and candidate.lightness < -12
                       and (near_floor or candidate.recess >= .42)
                       and near_ground(candidate, signed, visible))
            kind = 'door' if is_door else 'window'
            candidate_record = {'id': f'{direction}_{len(chosen)}', 'direction': direction, 'kind': kind,
                                'outline_xy': candidate.outline(measured.shape), 'bounds': candidate.bounds,
                                'surface_depth': round(float(np.median(measured[rows, cols])), 3),
                                'transparent': transparent, 'complete_pane': candidate in panes,
                                'closed_contrast': candidate.weakest_edge >= 5 and candidate.panel_lightness >= 25,
                                'recess': round(candidate.recess, 3), 'contrast': round(candidate.contrast, 2)}
            if candidate.triangle:
                candidate_record['pane_cells'] = candidate.pane_cells
                pane_rows, pane_cols = np.array(candidate.pane_cells).T
                candidate_record['surface_depth'] = round(float(np.median(measured[pane_rows, pane_cols])), 3)
            wall_records.append(candidate_record)
            if len(chosen) == 16:
                break
        for entry in wall_records:
            if entry['kind'] == 'window':
                entry['window_evidence'] = window_evidence(entry, wall_records)
                if entry['window_evidence'] is None:
                    continue
            y, x, bottom, right = entry['bounds']
            rows, cols = np.nonzero(visible[y:bottom, x:right])
            rows, cols = rows + y, cols + x
            if pane := entry.get('pane_cells'):
                rows, cols = np.array(pane).T
            cells = face.cells(rows, cols, levels[rows, cols], occupied.shape)
            protected[tuple(cells.T)] = True
        records.extend(wall_records)
    return records, protected, textures


def repeats_on_wall(entry, other):
    if (other is entry or other['direction'] != entry['direction'] or other['kind'] != 'window'
            or other['recess'] < .12 or abs(other['surface_depth'] - entry['surface_depth']) > .85):
        return False
    y, x, bottom, right = entry['bounds']
    oy, ox, obottom, oright = other['bounds']
    width, height = right-x, bottom-y
    same_size = abs(width - (oright-ox)) <= 1 and abs(height - (obottom-oy)) <= 1
    aligned = abs(y + bottom - oy - obottom) <= 2 or abs(x + right - ox - oright) <= 2
    return same_size and aligned


def window_evidence(entry, candidates):
    if entry.get('pane_cells'):
        return 'triangular_pane'
    if entry['complete_pane']:
        return 'transparent_pane'
    if entry['transparent']:
        return None
    if entry['recess'] >= .17 and entry['closed_contrast'] and entry['contrast'] >= 16:
        return 'closed_recessed_panel'
    if entry['recess'] >= .12 and any(repeats_on_wall(entry, other) for other in candidates):
        return 'repeated_panel'
    return None


def apply_detected_features(original, depths, occupied, materials, candidates, textures):
    plausible = []
    surface_depths, surface_masks = {}, {}
    for entry in candidates:
        if entry['kind'] != 'window':
            continue
        if entry['window_evidence']:
            plausible.append(GLBWindow(id=entry['id'], direction=entry['direction'], outline_xy=entry['outline_xy']))
            surface_depths[entry['id']] = entry['surface_depth']
            if pane := entry.get('pane_cells'):
                face = FACES[entry['direction']]
                mask = np.zeros((occupied.shape[face.up], occupied.shape[face.across]), dtype=bool)
                mask[tuple(np.array(pane).T)] = True
                surface_masks[entry['id']] = mask
        else:
            entry.update(status='held', reason='irregular_glazing' if entry['transparent'] else 'uncertain_window_material')
    occupied, materials, results = apply_glb_windows(
        original, depths, materials, plausible, base=occupied, surface_depths=surface_depths,
        surface_reasons={'insufficient_glb_recess', 'window_too_small'}, surface_masks=surface_masks,
    )
    evidence = {entry['id']: entry for entry in results}
    claimed = np.zeros_like(occupied)
    for entry in candidates:
        if entry['kind'] == 'window':
            entry.update(evidence.get(entry['id'], {}))
            continue
        face = FACES[entry['direction']]
        center = entry['surface_depth']
        outline = entry['outline_xy']
        detail = SurfaceDetail(id=entry['id'], kind='door', direction=entry['direction'], outline_xy=outline,
                               depth_range=(max(0., center-.24), min(64., center+.24)), material='sample_glb')
        cells = supported_detail_cells(detail, outline, 1., occupied, depths, materials, claimed)
        material, rgb = sampled_door_tone(textures[entry['direction']][0], outline, cells, face, occupied.shape)
        if material is None:
            entry.update(status='held', reason='insufficient_visible_glb_surface')
            continue
        points = tuple(cells.T)
        materials[points] = material
        claimed[points] = True
        entry.update(status='applied', method='material', material=material, sample_rgb=rgb, cells=cells.tolist())
    return occupied, materials
