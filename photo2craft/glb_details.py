"""Apply reviewed door panels and foliage to visible surfaces of the same GLB."""
from typing import Annotated, Literal

import numpy as np
from pydantic import Field, model_validator

from .glb_windows import resize_projected_outline
from .model import Identifier, Model, Number
from .orthographic import BACKGROUND_RGB, CELL_PIXELS, FACES, mesh_texture_image
from .orthographic_review import cell_mask, outline_pixel_mask
from .textures import MATERIAL_DTYPE, lab_colors, match_lab
from .topology import components
from .windows import Outline, valid_outline

DOOR_TONES = ('black_concrete', 'polished_deepslate', 'stone', 'polished_andesite', 'dark_oak_planks', 'oak_planks')


class SurfaceDetail(Model):
    id: Identifier
    kind: Literal['door', 'foliage']
    direction: Literal['front', 'right', 'back', 'left']
    outline_xy: Outline
    depth_range: tuple[Number, Number]
    material: Literal['sample_glb', 'light_blue_terracotta', 'gray_concrete', 'black_concrete', 'oak_leaves']

    @model_validator(mode='after')
    def check_detail(self):
        near, far = self.depth_range
        if not 0 <= near <= far <= 64:
            raise ValueError('표면 깊이 범위를 확인해 주세요.')
        if (self.kind == 'foliage') != (self.material == 'oak_leaves'):
            raise ValueError('문과 수풀에 대응하는 재질을 지정해 주세요.')
        return self


Dimension = Annotated[int, Field(ge=1, le=64)]


class DetailReference(Model):
    mesh_sha256: Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]
    extent: Annotated[int, Field(ge=16, le=64)]
    front_yaw: Number
    size: tuple[Dimension, Dimension, Dimension]
    details: list[SurfaceDetail] = Field(min_length=1, max_length=64)


def foliage_pixels(texture, shape):
    if texture is None:
        return np.zeros(shape, dtype=bool)
    rgb = np.asarray(texture).astype(np.int16)
    red, green, blue = rgb.transpose(2, 0, 1)
    foliage = (green > red + 5) & (green > blue + 5)
    height, width = shape
    return foliage.reshape(height, CELL_PIXELS, width, CELL_PIXELS).mean(axis=(1, 3)) >= .22


def sampled_door_tone(texture, outline, cells, face, size):
    if texture is None:
        return None, None
    height, width = size[face.up], size[face.across]
    rows, cols = cells[:, face.up], cells[:, face.across]
    if face.reverse_up:
        rows = height - 1 - rows
    if face.reverse_across:
        cols = width - 1 - cols
    panel = np.zeros((height, width), dtype=bool)
    panel[rows, cols] = True
    pixels = np.asarray(texture)
    supported = panel.repeat(CELL_PIXELS, axis=0).repeat(CELL_PIXELS, axis=1)
    supported &= outline_pixel_mask(valid_outline(outline), (height, width))
    supported &= np.any(pixels != BACKGROUND_RGB, axis=2)
    if not supported.any():
        return None, None
    sample = np.rint(np.median(pixels[supported], axis=0)).astype(np.uint8)
    palette, observed = lab_colors(sample[None], materials=DOOR_TONES)
    return str(match_lab(palette, observed, materials=DOOR_TONES)[0]), sample.tolist()


def supported_detail_cells(detail, outline, scale, occupied, depths, colors, claimed, foliage=None):
    face = FACES[detail.direction]
    depth = face.screen(depths[face.axis][int(face.high)])
    levels = face.visible_levels(occupied)
    mask = cell_mask(valid_outline(outline), depth.shape)
    start, end = (limit * scale for limit in detail.depth_range)
    usable = (mask & (levels >= 0) & (depth >= start - .35) & (depth <= end + .35)
              & (np.abs(depth - (levels + .5)) <= 1))
    if foliage is not None:
        usable &= foliage
    rows, cols = np.nonzero(usable)
    cells = face.cells(rows, cols, levels[rows, cols], occupied.shape)
    available = (colors[tuple(cells.T)] != 'glass') & ~claimed[tuple(cells.T)]
    if detail.kind == 'foliage':
        return cells[available]

    # Select one supported panel. A deeper opening or a foreground step can split the projection.
    supported = np.zeros_like(mask)
    supported[rows[available], cols[available]] = True
    panel = max(components(supported[..., None]), key=len, default=set())
    if len(panel) < max(2, .55 * mask.sum()):
        return cells[:0]
    rows, cols, _ = np.array(sorted(panel)).T
    if np.ptp(rows) < 1:
        return cells[:0]
    return face.cells(rows, cols, levels[rows, cols], occupied.shape)


def apply_reviewed_details(reference, mesh_digest, yaw, extent, model, positions, occupied, depths, colors):
    plan = DetailReference.model_validate_json(reference.read_bytes())
    if plan.mesh_sha256 != mesh_digest or plan.front_yaw % 360 != yaw % 360:
        raise ValueError('문·수풀 기준과 같은 GLB 및 정면 각도를 지정해 주세요.')
    if len({detail.id for detail in plan.details}) != len(plan.details):
        raise ValueError('각 문·수풀에 고유한 ID를 지정해 주세요.')
    updated = colors.astype(MATERIAL_DTYPE, copy=True)
    claimed = np.zeros_like(occupied)
    textures = {}
    foliage = {}
    records = []
    scale = extent / plan.extent
    for detail in plan.details:
        face = FACES[detail.direction]
        if (detail.kind == 'foliage' or detail.material == 'sample_glb') and detail.direction not in textures:
            textures[detail.direction] = mesh_texture_image(model, positions, np.asarray(occupied.shape), face)
        if detail.kind == 'foliage' and detail.direction not in foliage:
            foliage[detail.direction] = foliage_pixels(textures[detail.direction],
                                                       (occupied.shape[face.up], occupied.shape[face.across]))
        outline = resize_projected_outline(detail.outline_xy, face, plan.size, occupied.shape, scale)
        cells = supported_detail_cells(detail, outline, scale, occupied, depths, updated, claimed,
                                       foliage.get(detail.direction) if detail.kind == 'foliage' else None)
        record = {'id': detail.id, 'kind': detail.kind, 'direction': detail.direction}
        records.append(record)
        if not len(cells):
            record.update(status='held', reason='insufficient_visible_glb_surface')
            continue
        material = detail.material
        if material == 'sample_glb':
            material, rgb = sampled_door_tone(textures[detail.direction], outline, cells, face, occupied.shape)
            if material is None:
                record.update(status='held', reason='insufficient_glb_texture')
                continue
            record['sample_rgb'] = rgb
        coords = tuple(cells.T)
        record.update(status='applied', material=material, cells=cells.tolist(),
                      changed=int((updated[coords] != material).sum()))
        updated[coords] = material
        claimed[coords] = True
    return updated, records
