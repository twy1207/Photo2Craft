"""Choose one represented material for each supported part of the source GLB."""
from collections import Counter, defaultdict
from dataclasses import dataclass

import numpy as np

from .compile import COLORS
from .glb_features import facade_colors
from .glb_windows import wall_rim
from .material_cleanup import continuous_color_groups, wall_texture_pattern
from .orthographic import CELL_PIXELS, FACADES, FACES
from .textures import lab_colors, match_lab
from .wall_atlas import bridge_occluded_patches, visible_plane_patches


@dataclass(frozen=True)
class MaterialPatch:
    direction: str
    cells: np.ndarray
    tone: np.ndarray
    grain: np.ndarray
    material: str
    support: float
    chroma: np.ndarray
    rim_cells: np.ndarray | None = None
    rim_chroma: np.ndarray | None = None


def representative(names):
    material, votes = Counter(names).most_common(1)[0]
    return str(material), votes / len(names)


def contrasting_regions(lab, eligible):
    groups = sorted(continuous_color_groups(lab, np.zeros(eligible.shape), eligible), key=len, reverse=True)
    separate = np.zeros_like(eligible)
    primary = np.median(lab[tuple(groups[0].T)], axis=0)
    minimum = max(6, .09 * eligible.sum())
    for group in groups[1:]:
        if len(group) < minimum:
            break
        delta = np.abs(np.median(lab[tuple(group.T)], axis=0) - primary)
        if delta[0] >= 15 or np.linalg.norm(delta[1:]) >= 8:
            separate[tuple(group.T)] = True
    return separate


def planar_rim(mask, claimed, depth, core, *, roof):
    """Admit an adjacent cell when measured GLB depth continues the fitted plane."""
    edge = wall_rim(mask) & ~claimed & np.isfinite(depth)
    if not edge.any():
        return edge
    points = np.argwhere(core)
    design = np.column_stack((points, np.ones(len(points))))
    fitted = np.linalg.lstsq(design, depth[core], rcond=None)[0]
    if np.percentile(np.abs(depth[core] - design @ fitted), 85) > .48:
        return np.zeros_like(edge)
    y, x = np.nonzero(edge)
    expected = fitted[0] * y + fitted[1] * x + fitted[2]
    edge[y, x] = np.abs(depth[y, x] - expected) <= (.68 if roof else .52)
    return edge


def surface_material_patches(original, occupied, depths, colors, protected, textures, *, roof):
    height = occupied.shape[1]
    for direction in ('top',) if roof else FACADES:
        if direction not in textures:
            continue
        image, opacity = textures[direction]
        face = FACES[direction]
        depth = face.screen(depths[face.axis][int(face.high)])
        levels = face.visible_levels(occupied)
        lab, opacity = facade_colors(image, opacity, depth.shape)
        texture = wall_texture_pattern(image, depth.shape)
        supported = (levels >= 0) & (opacity >= .55) & (np.abs(depth - (levels + .5)) <= 1)
        planes = [mask for mask, _ in visible_plane_patches(original, depths, face)]
        if not planes:
            continue
        claimed = np.logical_or.reduce(planes)
        for mask in planes:
            rows, cols = np.nonzero(mask & supported & (opacity >= .75))
            cells = face.cells(rows, cols, levels[rows, cols], occupied.shape)
            if roof and (not len(cells) or np.median(cells[:, 1]) < .42 * height):
                continue
            eligible = ~protected[tuple(cells.T)] & (cells[:, 1] >= np.ceil(.1 * height))
            if eligible.sum() < 16:
                continue
            cells, rows, cols = cells[eligible], rows[eligible], cols[eligible]
            tones, patterns = lab[rows, cols], texture[rows, cols]
            tone = np.median(tones, axis=0)
            grain = np.median(patterns, axis=0)
            lightness = np.abs(tones[:, 0] - tone[0])
            chroma = np.linalg.norm(tones[:, 1:] - tone[1:], axis=1)
            grain_delta = np.linalg.norm(patterns - grain, axis=1)
            inliers = (chroma <= 7) & (lightness <= (17 if roof else 18))
            # A sustained color change accompanied by a texture change may be another material.
            inliers &= (lightness <= 8) | (grain_delta <= .075 + .65 * np.linalg.norm(grain))
            region = np.zeros_like(mask)
            region[rows, cols] = True
            separate = contrasting_regions(lab, region)
            inliers &= ~separate[rows, cols]
            if inliers.sum() < max(16, .55 * len(cells)):
                continue
            core_cells = cells[inliers]
            material, support = representative(colors[tuple(core_cells.T)])
            if support < .5:
                continue
            core = np.zeros_like(mask)
            core[rows[inliers], cols[inliers]] = True
            tone = np.median(tones[inliers], axis=0)
            candidate = mask | planar_rim(mask, claimed, depth, core, roof=roof)
            rim = (candidate & supported & ~core & ~separate
                   & (np.abs(lab[..., 0] - tone[0]) <= (34 if roof else 27))
                   & (np.linalg.norm(lab[..., 1:] - tone[1:], axis=-1) <= (10 if roof else 8)))
            y, x = np.nonzero(rim)
            extra = face.cells(y, x, levels[y, x], occupied.shape)
            use = ~protected[tuple(extra.T)] & (extra[:, 1] >= np.ceil(.1 * height))
            yield MaterialPatch(direction, core_cells, tone, grain, material, support, tones[inliers, 1:],
                                extra[use], lab[y[use], x[use], 1:])


def similar_surface(a, b, *, roof):
    delta = np.abs(a.tone - b.tone)
    grain_delta = np.linalg.norm(np.sort(a.grain) - np.sort(b.grain))
    grain_strength = max(np.linalg.norm(a.grain), np.linalg.norm(b.grain))
    return (delta[0] <= (23 if roof else 18) and np.linalg.norm(delta[1:]) <= 6
            and grain_delta <= .012 + .55 * grain_strength)


def occluded_wall_contacts(patches, depths, neighbors):
    # A canopy can hide the middle rows of one wall from this direction.
    for direction in FACADES:
        on_face = [(index, patch.cells) for index, patch in enumerate(patches) if patch.direction == direction]
        if len(on_face) < 2:
            continue
        face = FACES[direction]
        raw = depths[face.axis][int(face.high)]
        depth = np.floor(np.where(np.isfinite(raw), raw, -1)).astype(int)
        levels = depth if face.axis == 2 else depth.T
        masks = {}
        for index, cells in on_face:
            mask = np.zeros(levels.shape, dtype=bool)
            mask[cells[:, face.across], cells[:, 1]] = True
            masks[index] = mask
        for index, left in masks.items():
            for other, right in masks.items():
                if other <= index or other in neighbors[index]:
                    continue
                if not similar_surface(patches[index], patches[other], roof=False):
                    continue
                if len(bridge_occluded_patches((left, right), levels, face.high, max_gap=3)) == 1:
                    neighbors[index].add(other)
                    neighbors[other].add(index)


def adjacent_patches(patches, *, roof):
    labels = defaultdict(list)
    for index, patch in enumerate(patches):
        for cell in patch.cells.tolist():
            labels[tuple(cell)].append(index)
    neighbors = [set() for _ in patches]
    for index, patch in enumerate(patches):
        contact = defaultdict(set)
        for x, y, z in patch.cells.tolist():
            points = [(x, y, z)] if not roof else []
            for dy in ((-1, 0, 1) if roof else (0,)):
                points.extend(((x + 1, y + dy, z), (x - 1, y + dy, z), (x, y + dy, z + 1), (x, y + dy, z - 1)))
            for point in points:
                for other in labels.get(point, ()):
                    if other > index:
                        contact[other].add((x, y, z))
            if not roof:
                for dx, dz in ((-1, -1), (-1, 1), (1, -1), (1, 1)):
                    for other in labels.get((x + dx, y, z + dz), ()):
                        if other > index and FACES[patch.direction].axis != FACES[patches[other].direction].axis:
                            contact[other].add((x, y, z))
        for other, touching in contact.items():
            if len(touching) >= 4 and similar_surface(patch, patches[other], roof=roof):
                neighbors[index].add(other)
                neighbors[other].add(index)
    return neighbors


def paint_cells(points, chroma, material, pigment, colors, protected, colored):
    cells = tuple(points.T)
    use = ~protected[cells]
    strength = np.linalg.norm(pigment)
    if strength >= 14:
        # A neutral fascia can share a plane with a deeply shaded colored wall.
        use &= (chroma @ (pigment / strength)) >= max(3, .1 * strength)
    else:
        use &= ~colored[cells]
    target = tuple(axis[use] for axis in cells)
    changed = int(np.count_nonzero(colors[target] != material))
    colors[target] = material
    protected[cells] = True
    return changed


def paint_surface_parts(patches, colors, protected, depths, *, roof):
    patches = sorted(patches, key=lambda patch: (not roof and patch.support < .75, -len(patch.cells)))
    if not patches:
        return 0
    names = tuple(COLORS)
    palette, _ = lab_colors(np.empty((0, 3), dtype=np.uint8), materials=names)
    pigments = dict(zip(names, palette[:, 1:]))
    colored_names = [name for name, pigment in pigments.items() if np.linalg.norm(pigment) >= 14]
    colored = np.isin(colors, colored_names)
    neighbors = adjacent_patches(patches, roof=roof)
    if not roof:
        occluded_wall_contacts(patches, depths, neighbors)
    visited = set()
    rims = []
    changed = 0
    for index, anchor in enumerate(patches):
        if index in visited:
            continue
        if not roof and anchor.support < .7:
            continue
        pigment = pigments[anchor.material]
        visited.add(index)
        pending = [index]
        while pending:
            current = pending.pop()
            patch = patches[current]
            changed += paint_cells(patch.cells, patch.chroma, anchor.material, pigment, colors, protected, colored)
            if patch.rim_cells is not None and len(patch.rim_cells):
                rims.append((patch.rim_cells, patch.rim_chroma, anchor.material, pigment))
            for neighbor in sorted(neighbors[current] - visited):
                if similar_surface(anchor, patches[neighbor], roof=roof):
                    visited.add(neighbor)
                    pending.append(neighbor)
    if rims:
        proposed = np.full(colors.shape, '', dtype=colors.dtype)
        for points, _, material, _ in rims:
            cells = tuple(points.T)
            previous = proposed[cells]
            protected[cells] |= (previous != '') & (previous != material)
            proposed[cells] = material
        for points, chroma, material, pigment in rims:
            changed += paint_cells(points, chroma, material, pigment, colors, protected, colored)
    return changed


def projected_post_tone(post, directions, views, shape):
    height = shape[1]
    for direction in directions:
        face = FACES[direction]
        rgb, opacity, levels = views[direction]
        across = post.center[face.across // 2]
        depth = post.column[face.axis // 2]
        if face.reverse_across:
            across = shape[face.across] - across
        column = int(across)
        if not 0 <= column < levels.shape[1]:
            continue
        visible = levels[height - post.top:height - post.bottom, column]
        if ((visible >= 0) & (np.abs(visible - depth) <= 1)).mean() < .75:
            continue
        u = round(across * CELL_PIXELS)
        start = round((height - post.top + .5) * CELL_PIXELS)
        end = round((height - post.bottom - .5) * CELL_PIXELS)
        band = np.s_[start:end, max(0, u - 2):u + 3]
        opaque = opacity[band]
        if opaque.size and opaque.mean() >= .65:
            _, samples = lab_colors(rgb[band][opaque])
            tone = np.median(samples, axis=0)
            tone[0] = np.percentile(samples[:, 0], 65)
            return tone
    return None


def repeated_post_materials(rows, occupied, sampled_cells, tones, palette, protected, projections):
    materials = {}
    views = {name: (np.asarray(image), opacity, FACES[name].visible_levels(occupied))
             for name, (image, opacity) in projections.items() if name in FACADES}
    for row in rows:
        span = np.ptp([post.center for post in row], axis=0)
        # Inspect the face that shows the row across the screen first.
        directions = sorted(views, key=lambda name: -span[FACES[name].across // 2])
        measured, samples = [], []
        for post in row:
            points = post.shaft[(post.shaft[:, [0, 2]] == post.column).all(axis=1)]
            cells = tuple(points.T)
            valid = occupied[cells] & sampled_cells[cells] & ~protected[cells]
            if valid.sum() >= 3:
                measured.append(post)
                tone = projected_post_tone(post, directions, views, occupied.shape)
                samples.append(np.median(tones[cells][valid], axis=0) if tone is None else tone)
        if len(samples) < 3:
            continue
        samples = np.asarray(samples)
        delta = np.abs(samples - np.median(samples, axis=0))
        similar = (delta[:, 0] <= 24) & (np.linalg.norm(delta[:, 1:], axis=1) <= 7)
        if similar.sum() < max(3, .75 * len(row)):
            continue
        material, support = representative(match_lab(palette, samples[similar]))
        if support >= 2 / 3:
            for post, match in zip(measured, similar):
                if match:
                    materials[id(post)] = material
    return materials


def paint_posts(posts, rows, occupied, sampled, colors, protected, *, projections=None):
    if not posts:
        return 0
    indices, rgb = sampled
    palette, lab = lab_colors(rgb)
    tones = np.zeros((*occupied.shape, 3))
    tones.reshape(-1, 3)[indices] = lab
    sampled_cells = np.zeros_like(occupied)
    sampled_cells.flat[indices] = True
    common_materials = repeated_post_materials(rows, occupied, sampled_cells, tones, palette, protected,
                                               projections or {})
    changed = 0
    for post in posts:
        shaft = tuple(post.shaft.T)
        available = occupied[shaft] & ~protected[shaft]
        visible = available & sampled_cells[shaft]
        protected[shaft] = True
        if material := common_materials.get(id(post)):
            target = tuple(axis[available] for axis in shaft)
            changed += int(np.count_nonzero(colors[target] != material))
            colors[target] = material
            continue
        cells = tuple(axis[visible] for axis in shaft)
        if len(cells[0]) < 4:
            continue
        center = np.median(tones[cells], axis=0)
        delta = np.abs(tones[cells] - center)
        similar = (delta[:, 0] <= 29) & (np.linalg.norm(delta[:, 1:], axis=1) <= 7)
        if similar.sum() < max(4, .65 * len(similar)):
            continue
        target = tuple(axis[similar] for axis in cells)
        material, support = representative(colors[target])
        if support >= .5:
            hue_distance = np.linalg.norm(tones[shaft][:, 1:] - center[1:], axis=1)
            whole_shaft = available & ((hue_distance <= 8) | ~sampled_cells[shaft])
            target = tuple(axis[whole_shaft] for axis in shaft)
            changed += int(np.count_nonzero(colors[target] != material))
            colors[target] = material
    return changed


def unify_part_materials(original, occupied, depths, sampled, colors, facade_textures, protected, posts, rows):
    updated = colors.copy()
    protected = protected | np.isin(colors, ('glass', 'oak_leaves'))
    changed = {'columns': paint_posts(posts, rows, occupied, sampled, updated, protected, projections=facade_textures)}
    for kind in ('roof', 'walls'):
        patches = surface_material_patches(
            original, occupied, depths, updated, protected, facade_textures, roof=kind == 'roof',
        )
        changed[kind] = paint_surface_parts(patches, updated, protected, depths, roof=kind == 'roof')
    return updated, changed
