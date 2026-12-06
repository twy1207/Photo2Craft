"""Suggest material changes for small spots surrounded by the same GLB surface."""

from collections import defaultdict

import numpy as np

from .material_cleanup import matching_pattern, wall_texture_pattern
from .mesh import grid_coordinates, load_mesh, review_vertices
from .orthographic import FACADES, FACES, mesh_texture_image
from .surfaces import mesh_depths, neighboring_cells
from .textures import lab_colors, material_grid, sample_texture
from .wall_atlas import visible_plane_patches


# Maximum spot area, minimum surrounding contact, maximum L* and chroma gaps.
STRENGTHS = {'light': (4, .72, 17, 8), 'normal': (12, .62, 26, 10), 'strong': (40, .47, 40, 12)}


def protected_cells(report):
    protected = {
        tuple(point)
        for key in ('automatic_features', 'surface_details', 'reviewed_wall_materials')
        for feature in report.get(key, []) if feature.get('status', 'applied') == 'applied'
        for point in feature.get('cells', [])
    }
    for window in report.get('windows', {}).get('applied', []):
        protected.update(tuple(point) for point in window.get('glass_cells', window.get('cells', [])))
    for post in report.get('posts', {}).get('applied', []):
        x, z = post['column']
        protected.update((x, y, z) for y in range(post['bottom'], post['top'] + 1))
    return protected


def plane_spots(materials, depth, colors, valid, locked, patterns, *, fit_plane=True):
    points = np.argwhere(valid)
    if len(points) < 6:
        return
    residual = depth
    if fit_plane:
        design = np.column_stack((points, np.ones(len(points))))
        measured = depth[valid]
        plane, *_ = np.linalg.lstsq(design, measured, rcond=None)
        residual = np.zeros_like(depth)
        residual[valid] = measured - design @ plane

    labels = {}
    groups = []
    for first in map(tuple, points.tolist()):
        if first in labels:
            continue
        label = len(groups)
        group = [first]
        labels[first] = label
        for point in group:
            for neighbor in neighboring_cells(point):
                y, x = neighbor
                if (0 <= y < valid.shape[0] and 0 <= x < valid.shape[1] and valid[neighbor]
                        and neighbor not in labels and materials[neighbor] == materials[first]
                        and abs(residual[point] - residual[neighbor]) <= .6):
                    labels[neighbor] = label
                    group.append(neighbor)
        groups.append(group)

    for label, group in enumerate(groups):
        if len(group) > STRENGTHS['strong'][0] or any(locked[point] for point in group):
            continue
        contacts = defaultdict(list)
        boundary = 0
        for point in group:
            for neighbor in neighboring_cells(point):
                other = labels.get(neighbor)
                if other == label:
                    continue
                boundary += 1
                if (other is not None and len(groups[other]) >= max(5, 2 * len(group))
                        and materials[neighbor] != materials[point]
                        and abs(residual[point] - residual[neighbor]) <= .45):
                    contacts[other].append(neighbor)
        if not contacts:
            continue
        anchor, perimeter = max(contacts.items(), key=lambda item: (len(item[1]), -item[0]))
        contact = len(perimeter) / boundary
        if contact < STRENGTHS['strong'][1]:
            continue

        spot = tuple(np.array(group).T)
        rim = tuple(np.array(sorted(set(perimeter))).T)
        reference = np.median(colors[rim], axis=0)
        difference = colors[spot] - reference
        lightness = np.percentile(np.abs(difference[:, 0]), 85)
        chroma = np.percentile(np.linalg.norm(difference[:, 1:], axis=1), 85)
        if lightness > 22:
            if patterns is None:
                continue
            pair = np.array([np.median(patterns[pixels], axis=0) for pixels in (spot, rim)])
            if not matching_pattern(pair, 0, 1):
                continue
        target = materials[groups[anchor][0]]
        for strength, (area, support, light, hue) in STRENGTHS.items():
            if len(group) <= area and contact >= support and lightness <= light and chroma <= hue:
                yield strength, spot, target


def surface_color_spots(occupied, materials, depths, sampled, textures, locked):
    shape = occupied.shape
    available = np.zeros(shape, dtype=bool)
    available.flat[sampled[0]] = True
    available &= ~np.isin(materials, ('glass', 'oak_leaves'))
    colors = np.zeros((*shape, 3))
    colors.reshape(-1, 3)[sampled[0]] = lab_colors(sampled[1])[1]
    suggestions = {strength: defaultdict(set) for strength in STRENGTHS}
    for direction in ('top', *FACADES):
        face = FACES[direction]
        depth = face.screen(depths[face.axis][int(face.high)])
        texture = textures.get(direction)
        patterns = wall_texture_pattern(texture, depth.shape) if texture is not None else None
        levels = face.visible_levels(occupied)
        rows, cols = np.nonzero(levels >= 0)
        lookup = np.zeros((*depth.shape, 3), dtype=int)
        lookup[rows, cols] = face.cells(rows, cols, levels[rows, cols], shape)
        points = tuple(lookup.transpose(2, 0, 1))
        valid = (levels >= 0) & available[points] & (np.abs(depth - levels - .5) < 1.15)
        visible_materials, visible_colors = materials[points], colors[points]
        visible_locked = locked[points]
        covered = np.zeros(depth.shape, dtype=bool)
        patches = []
        for mask, _ in visible_plane_patches(occupied, depths, face):
            covered |= mask
            patches.append((valid & mask, visible_locked, True))
        # On fragmented surfaces require neighboring GLB depths to agree directly.
        patches.append((valid, visible_locked | covered, False))
        for mask, protected, fit_plane in patches:
            for strength, pixels, material in plane_spots(visible_materials, depth, visible_colors, mask,
                                                          protected, patterns, fit_plane=fit_plane):
                for point in map(tuple, lookup[pixels].tolist()):
                    suggestions[strength][point].add(material)
    result, accepted = {}, {}
    for strength, changes in suggestions.items():
        for point, names in changes.items():
            if len(names) == 1:
                accepted.setdefault(point, next(iter(names)))
        result[strength] = accepted.copy()
    return result


def suggest_color_cleanup(mesh, entry, report):
    model = load_mesh(mesh, materials=True)
    vertices = review_vertices(model.vertices, local_views=report.get('view_source') != 'provided_clay')
    positions, grid = grid_coordinates(vertices, report['front_yaw'], entry['extent'])
    if grid.size.tolist() != entry['size']:
        raise ValueError('이 결과와 GLB의 블록 격자가 일치하지 않습니다.')
    sampled = sample_texture(model, positions, grid.size)
    if sampled is None or not len(sampled[0]):
        raise ValueError('이 GLB에는 색 통합에 사용할 표면 텍스처가 없습니다.')

    shape = tuple(grid.size)
    rows, palette = entry['scene']['blocks'], entry['scene']['palette']
    cells = np.array([row[:3] for row in rows]).T
    indices = np.full(shape, -1, dtype=int)
    indices[tuple(cells)] = np.arange(len(rows))
    materials = material_grid(shape, np.ravel_multi_index(cells, shape),
                              [palette[row[3]].removeprefix('minecraft:') for row in rows])
    locked = np.zeros(shape, dtype=bool)
    for point in protected_cells(report):
        if len(point) == 3 and all(0 <= value < size for value, size in zip(point, shape)):
            locked[point] = True
    depths = mesh_depths(positions, model.faces, grid.size)
    textures = {direction: mesh_texture_image(model, positions, grid.size, FACES[direction])
                for direction in ('top', *FACADES)}
    suggestions = surface_color_spots(indices >= 0, materials, depths, sampled, textures, locked)
    return {strength: sorted([int(indices[point]), f'minecraft:{name}'] for point, name in changes.items())
            for strength, changes in suggestions.items()}
