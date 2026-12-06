"""Transfer material between reviewed wall patches in the same GLB."""
from collections import Counter
from typing import Annotated, Literal

import numpy as np
from pydantic import Field

from .glb_details import Dimension
from .glb_features import facade_lab
from .glb_windows import resize_projected_outline
from .model import Model, Number
from .orthographic import FACES
from .orthographic_review import cell_mask
from .wall_atlas import visible_plane_patches
from .windows import Outline, valid_outline


class WallRegion(Model):
    direction: Literal['front', 'right', 'back', 'left']
    outline_xy: Outline
    depth: Annotated[Number, Field(ge=0, le=64)] | None = None


class WallMaterialMatch(Model):
    mesh_sha256: Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]
    extent: Annotated[int, Field(ge=16, le=64)]
    front_yaw: Number
    size: tuple[Dimension, Dimension, Dimension]
    lit_wall: WallRegion
    shaded_walls: list[WallRegion] = Field(min_length=1, max_length=16)


def reviewed_wall_patch(region, plan, extent, original, occupied, depths, colors, textures, protected):
    face = FACES[region.direction]
    image = textures.get(region.direction)
    if image is None:
        return None
    depth = face.screen(depths[face.axis][int(face.high)])
    levels = face.visible_levels(occupied)
    scale = extent / plan.extent
    outline = resize_projected_outline(region.outline_xy, face, plan.size, original.shape, scale)
    region_mask = cell_mask(valid_outline(outline), depth.shape)
    evidence = region_mask & (levels >= 0) & (np.abs(depth - (levels + .5)) <= 1)
    if region.depth is None:
        patches = (mask & evidence for mask, _ in visible_plane_patches(original, depths, face))
        supported = max(patches, key=np.count_nonzero, default=np.zeros_like(evidence))
        minimum = .55 * region_mask.sum()
    else:
        # The recorded wall depth separates the wall from a nearer canopy when a smaller grid merges their outlines.
        supported = evidence & (np.abs(depth - region.depth * scale) <= .4)
        minimum = .5 * evidence.sum()
    if supported.sum() < max(12, minimum):
        return None
    rows, cols = np.nonzero(supported)
    cells = face.cells(rows, cols, levels[rows, cols], occupied.shape)
    points = tuple(cells.T)
    eligible = ~protected[points] & (colors[points] != 'glass')
    if eligible.sum() < max(12, .55 * len(cells)):
        return None
    lab = facade_lab(image, depth.shape)
    return cells[eligible], lab[rows[eligible], cols[eligible]]


def reapply_reviewed_wall_materials(reference, mesh_digest, yaw, extent, original, occupied, depths,
                                    colors, textures, protected):
    plan = WallMaterialMatch.model_validate_json(reference.read_bytes())
    if plan.mesh_sha256 != mesh_digest or plan.front_yaw % 360 != yaw % 360:
        raise ValueError('외벽 재질 기준과 같은 GLB 및 정면 각도를 지정해 주세요.')
    lit = reviewed_wall_patch(plan.lit_wall, plan, extent, original, occupied, depths, colors, textures, protected)
    if lit is None:
        return colors, [{'changed': 0, 'reason': 'insufficient_lit_wall_support'}]
    lit_cells, lit_tones = lit
    material, count = Counter(colors[tuple(lit_cells.T)]).most_common(1)[0]
    if count < .55 * len(lit_cells):
        return colors, [{'changed': 0, 'reason': 'insufficient_material_evidence'}]
    lit_lightness = np.median(lit_tones[:, 0])
    result = colors.copy()
    records = []
    for region in plan.shaded_walls:
        record = {'direction': region.direction, 'changed': 0}
        records.append(record)
        shaded = reviewed_wall_patch(region, plan, extent, original, occupied, depths, colors, textures, protected)
        if shaded is None:
            record['reason'] = 'insufficient_wall_support'
            continue
        shade_cells, shade_tones = shaded
        shade_center = np.median(shade_tones, axis=0)
        if lit_lightness - shade_center[0] < 15:
            record['reason'] = 'insufficient_shadow_evidence'
            continue
        delta = shade_tones - shade_center
        similar = (delta[:, 0] >= -10) & (delta[:, 0] <= 5) & (np.linalg.norm(delta[:, 1:], axis=1) <= 8)
        changed = shade_cells[similar & (result[tuple(shade_cells.T)] != material)]
        result[tuple(changed.T)] = material
        record.update(material=str(material), changed=len(changed), cells=changed.tolist())
    return result, records
