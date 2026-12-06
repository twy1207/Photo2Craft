"""Sample GLB colors on the block grid and map them to Minecraft materials."""
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageCms, ImageColor

from .compile import COLORS, DETAIL_COLORS
from .mesh import triangle_hits
from .topology import components

PALETTE = tuple(name for name in COLORS if name != 'glass' and name not in DETAIL_COLORS)
MATERIAL_DTYPE = f'U{max(map(len, COLORS))}'


def lab_colors(samples, *, materials=PALETTE):
    reference = np.array([ImageColor.getrgb(COLORS[name]) for name in materials], dtype=np.uint8)
    rgb = Image.fromarray(np.concatenate((reference, samples))[None, :, :])
    encoded = np.asarray(ImageCms.profileToProfile(rgb, ImageCms.createProfile('sRGB'),
                                                   ImageCms.createProfile('LAB'), outputMode='LAB'))[0]
    # Pillow stores the two signed chroma channels in unsigned bytes.
    lab = np.column_stack((encoded[:, 0] * (100 / 255), encoded[:, 1:].view(np.int8)))
    return lab[:len(materials)], lab[len(materials):]


def match_lab(palette, samples, *, materials=PALETTE):
    distances = ((samples[:, None] - palette[None, :]) ** 2).sum(axis=2)
    return np.asarray(materials)[distances.argmin(axis=1)]


def match_colors(samples):
    return match_lab(*lab_colors(samples))


def sample_texture(mesh, positions, shape):
    from trimesh.triangles import closest_point, points_to_barycentric
    from trimesh.visual.color import uv_to_color

    visual = mesh.visual
    material = getattr(visual, 'material', None)
    texture = getattr(material, 'baseColorTexture', None)
    uv = getattr(visual, 'uv', None)
    if texture is None or uv is None or not np.isfinite(uv).all():
        return None

    distance = np.full(int(np.prod(shape)), np.inf)
    coordinates = np.zeros((len(distance), 2))
    for cells, faces in triangle_hits(positions, mesh.faces, shape):
        if not len(cells):
            continue
        keys = np.ravel_multi_index(cells.T, shape)
        triangles = positions[mesh.faces[faces]]
        centers = cells + .5
        points = closest_point(triangles, centers)
        errors = ((points - centers) ** 2).sum(axis=1)
        order = np.lexsort((errors, keys))
        _, first = np.unique(keys[order], return_index=True)
        best = order[first]
        best = best[errors[best] < distance[keys[best]]]
        if len(best):
            barycentric = points_to_barycentric(triangles[best], points[best])
            texels = (uv[mesh.faces[faces[best]]] * barycentric[:, :, None]).sum(axis=1)
            distance[keys[best]] = errors[best]
            coordinates[keys[best]] = texels

    sampled = np.isfinite(distance) & np.isfinite(coordinates).all(axis=1)
    texels = uv_to_color(coordinates[sampled], texture)
    factor = getattr(material, 'baseColorFactor', None)
    if factor is not None:
        texels = np.rint(texels * (factor / 255)).astype(np.uint8)
    opaque = texels[:, 3] >= 128
    return np.flatnonzero(sampled)[opaque], texels[opaque, :3]


def material_grid(shape, indices, names):
    materials = np.full(shape, 'white_concrete', dtype=MATERIAL_DTYPE)
    materials.flat[indices] = names
    return materials


def texture_materials(mesh, positions, shape):
    sampled = sample_texture(mesh, positions, shape)
    if sampled is None:
        return None
    indices, rgb = sampled
    return material_grid(shape, indices, match_colors(rgb))


@dataclass(frozen=True)
class MaterialRegion:
    surface: np.ndarray
    material: str

    def description(self, number):
        return {'region': number, 'draft_block': self.material, 'surface_cells': len(self.surface)}


def material_regions(occupied, materials):
    if materials is None:
        return []
    regions = []
    for name in np.unique(materials[occupied]):
        for part in components(occupied & (materials == name)):
            if len(part) >= 5:
                regions.append(MaterialRegion(np.array(sorted(part)), str(name)))
    return sorted(regions, key=lambda region: (-len(region.surface), tuple(region.surface[0])))[:16]


def final_materials(materials, original, final, regions, replacements):
    if materials is None:
        return None
    result = materials.copy()
    for number, name in replacements.items():
        result[tuple(regions[number - 1].surface.T)] = name

    # A corrected boundary can extend a row outside the original texture samples.
    # Borrow the nearest retained surface color, falling back to the replaced cell.
    shape = np.array(original.shape)
    for point in np.argwhere(final & ~original):
        start, stop = np.maximum(0, point - 2), np.minimum(shape, point + 3)
        selection = tuple(slice(a, b) for a, b in zip(start, stop))
        neighbors = np.argwhere(original[selection]) + start
        if len(neighbors):
            order = ((neighbors - point) ** 2).sum(axis=1)
            nearest = neighbors[np.lexsort((~final[tuple(neighbors.T)], order))[0]]
            result[tuple(point)] = result[tuple(nearest)]
    return result
