"""Prepare independent surface corrections and apply reviewed regions."""
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageColor, ImageDraw

from .clay import RESOLUTION, projected_faces
from .compile import COLORS
from .surfaces import (block_levels, coherent_patches, exposed_levels, fill_wall_footings,
                       move_boundary, patch_fit, plane_samples, roof_gaps, surface_steps)
from .topology import components, keeps_connections


@dataclass(frozen=True)
class SurfaceRegion:
    kind: str
    axis: int
    side: int
    surface: np.ndarray
    added: np.ndarray
    removed: np.ndarray

    def description(self, number):
        return {'region': number, 'kind': self.kind, 'surface_cells': len(self.surface),
                'added': len(self.added), 'removed': len(self.removed)}


def surface_regions(original, depths):
    shape = np.array(original.shape)
    regions = []
    base = exposed_levels(original, 1, 0)
    footing = fill_wall_footings(original, depths[1][0], contact=base) & ~original
    footing_cells = np.argwhere(footing)
    for part in components(footing.any(axis=1)[:, None, :]):
        columns = np.array(sorted(part))[:, [0, 2]]
        surface = np.insert(columns, 1, base[tuple(columns.T)], axis=1)
        mask = np.zeros(base.shape, dtype=bool)
        mask[tuple(columns.T)] = True
        added = footing_cells[mask[footing_cells[:, 0], footing_cells[:, 2]]]
        regions.append(SurfaceRegion('footing', 1, 0, surface, added, np.empty((0, 3), dtype=int)))

    for axis, sides in depths.items():
        for side, depth in enumerate(sides):
            levels = exposed_levels(original, axis, side)
            roof = axis == 1 and side == 1
            centers, fits = plane_samples(depth, axis, side, shape, radius=2 if roof else 3, include_base=roof)
            sampled = np.zeros(depth.shape, dtype=bool)
            sampled[tuple(centers.T)] = True
            for members in coherent_patches(centers, fits):
                if len(members) < 12:
                    continue
                columns = centers[members]
                measured = depth[tuple(columns.T)]
                plane = patch_fit(columns, measured, fits[members])
                if plane is None or (np.abs(columns @ plane[:2] + plane[2] - measured) <= .52).mean() < .88:
                    continue
                roof_region = roof and np.median(measured) >= shape[1] * .27
                if roof_region:
                    extra = roof_gaps(depth, columns, sampled, plane)
                    sampled[tuple(extra.T)] = True
                    columns = np.concatenate((columns, extra))
                columns = columns[levels[tuple(columns.T)] >= 0]
                if not len(columns):
                    continue
                predicted = np.column_stack((np.broadcast_to(plane[:2], columns.shape),
                                             columns @ plane[:2] + plane[2]))
                targets = block_levels(predicted, shape[axis], side)
                candidate = original.copy()
                move_boundary(candidate, axis, side, columns, targets)
                added, removed = np.argwhere(candidate & ~original), np.argwhere(original & ~candidate)
                if len(added) or len(removed):
                    kind = 'wall' if axis != 1 else ('roof' if roof_region else 'floor')
                    surface = np.insert(columns, axis, levels[tuple(columns.T)], axis=1)
                    regions.append(SurfaceRegion(kind, axis, side, surface, added, removed))
    # Use stable IDs for an unchanged mesh and grid, regardless of traversal order.
    return sorted(regions, key=lambda region: (region.kind, region.axis, region.side,
                                               min(map(tuple, region.surface))))


def apply_regions(original, depths, regions, flatten, *, protected_air=None):
    result = original.copy()
    applied, skipped = [], []
    protected = np.zeros_like(original)
    steps = surface_steps(original, depths)
    for number, region in enumerate(regions, 1):
        if number not in flatten:
            protected[tuple(region.surface.T)] = True
    for number, region in enumerate(regions, 1):
        if number not in flatten:
            continue
        added, removed = tuple(region.added.T), tuple(region.removed.T)
        if protected_air is not None and protected_air[added].any():
            skipped.append({'region': number, 'reason': 'protected_opening'})
            continue
        if protected[removed].any() or protected[added].any():
            skipped.append({'region': number, 'reason': 'protected_or_already_changed'})
            continue
        candidate = result.copy()
        candidate[removed] = False
        candidate[added] = True
        if not keeps_connections(result, candidate):
            skipped.append({'region': number, 'reason': 'connectivity'})
            continue
        new_steps = surface_steps(candidate, depths)
        if any(new > old for old, new in zip(steps, new_steps)):
            skipped.append({'region': number, 'reason': 'surface_steps'})
            continue
        result = candidate
        steps = new_steps
        protected[added] = True
        protected[removed] = True
        applied.append(region.description(number))
    return result, {'applied': applied, 'skipped': skipped}


def numbered_view(original, regions, grid, yaw, *, materials=None):
    """Draw the same perspective as Clay with region IDs on visible faces."""
    face_labels, base_labels = {}, {}
    for number, region in enumerate(regions, 1):
        for cell in region.surface.tolist():
            if materials is not None or (region.axis == 1 and region.side == 0):
                # An elevated Clay camera can only show the visible sides of the base.
                base_labels.setdefault(tuple(cell), number)
            else:
                face_labels.setdefault((region.axis, region.side, *cell), number)
    faces, screen, normals = projected_faces(original, grid, yaw)
    screen = np.rint(screen).astype(int)
    rgb = {name: ImageColor.getrgb(color) for name, color in COLORS.items()}
    image = Image.new('RGB', (RESOLUTION, RESOLUTION), (26, 31, 38))
    ids = Image.new('I', image.size)
    draw, draw_ids = ImageDraw.Draw(image), ImageDraw.Draw(ids)
    for face, corners, normal in zip(faces.tolist(), screen.tolist(), normals):
        polygon = list(map(tuple, corners))
        number = face_labels.get(tuple(face), base_labels.get(tuple(face[2:]), 0))
        shade = int(130 + 75 * normal)
        color = (shade,) * 3
        if materials is not None:
            color = tuple(int(channel * (0.8 + 0.2 * normal)) for channel in rgb[materials[tuple(face[2:])]])
        elif number:
            color = (95, shade, 225)
        draw.polygon(polygon, fill=color)
        draw_ids.polygon(polygon, fill=number)
    pixels = np.asarray(ids)
    visible = []
    for number in np.unique(pixels).tolist():
        if not number:
            continue
        yx = np.argwhere(pixels == number)
        if len(yx) < 4:
            continue
        y, x = yx[np.argmin(np.sum((yx - np.median(yx, axis=0)) ** 2, axis=1))]
        label = f'M{number}' if materials is not None else str(number)
        draw.text((int(x), int(y)), label, anchor='mm', fill='white',
                  stroke_width=2, stroke_fill='black')
        visible.append(number)
    return image, visible
