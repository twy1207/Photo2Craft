"""Fill reviewed floor regions on the existing block grid."""
from typing import Annotated, Literal

import numpy as np
from pydantic import Field, StrictInt, model_validator

from .model import Model
from .surfaces import exposed_levels
from .topology import components


class FloorFootprint(Model):
    x: tuple[StrictInt, StrictInt]
    z: tuple[StrictInt, StrictInt]

    @model_validator(mode='after')
    def ordered_bounds(self):
        if any(not 0 <= lo <= hi for lo, hi in (self.x, self.z)):
            raise ValueError('바닥 범위는 0 이상의 작은 좌표부터 지정해 주세요.')
        return self

    def slices(self, shape):
        if self.x[1] >= shape[0] or self.z[1] >= shape[2]:
            raise ValueError('바닥 범위가 블록 격자를 벗어납니다.')
        return slice(self.x[0], self.x[1] + 1), slice(self.z[0], self.z[1] + 1)


class FloorRegion(FloorFootprint):
    mode: Literal['foundation', 'surface']
    y: StrictInt
    max_fill: Annotated[StrictInt, Field(ge=1, le=8)] = 2


class FloorPlan(Model):
    regions: list[FloorRegion] = Field(min_length=1, max_length=32)
    protected: list[FloorFootprint] = Field(default_factory=list, max_length=64)

    def validate_grid(self, shape):
        for area in (*self.regions, *self.protected):
            area.slices(shape)
        if any(not 0 <= region.y < shape[1] for region in self.regions):
            raise ValueError('바닥 기준 높이가 블록 격자를 벗어납니다.')


def floor_additions(occupied, region, protected):
    x, z = region.slices(occupied.shape)
    area = occupied[x, :, z]
    levels = np.arange(occupied.shape[1])[None, :, None]
    top = region.mode == 'surface'
    edges = exposed_levels(area, 1, int(top))
    gap = region.y - edges if top else edges - region.y
    candidates = (edges >= 0) & (gap > 0) & (gap <= region.max_fill)
    edge_levels = edges[:, None, :]
    if top:
        fill = (levels > edge_levels) & (levels <= region.y)
    else:
        wall_run = (levels >= edge_levels) & (levels < edge_levels + 5)
        candidates &= (area & wall_run).sum(axis=1) >= 3
        fill = (levels >= region.y) & (levels < edge_levels)
    allowed = ~(fill & protected[x, :, z]).any(axis=1)
    anchors = (edges == region.y) & ~protected[x, region.y, z]
    candidates &= allowed
    supported = np.zeros_like(candidates)
    if anchors.any():
        for part in components((anchors | candidates)[:, None, :]):
            if any(anchors[u, v] for u, _, v in part):
                us, _, vs = zip(*part)
                supported[us, vs] = True
    return fill & (candidates & supported)[:, None, :], int(anchors.sum())


def apply_floor_plan(occupied, original, depths, plan, *, protected_air=None):
    from .feature_review import protect_through_air, through_apertures

    plan.validate_grid(occupied.shape)
    protected = np.zeros_like(occupied) if protected_air is None else protected_air.copy()
    protect_through_air(protected, through_apertures(original, depths))
    for area in plan.protected:
        x, z = area.slices(occupied.shape)
        protected[x, :, z] = True

    result = occupied.copy()
    reports = []
    for region in plan.regions:
        fill, anchors = floor_additions(occupied, region, protected)
        x, z = region.slices(occupied.shape)
        destination = result[x, :, z]
        reports.append({**region.model_dump(mode='json'), 'anchors': anchors,
                        'added': int(np.count_nonzero(fill & ~destination))})
        destination |= fill
    return result, {'regions': reports, 'added': int(np.count_nonzero(result & ~occupied))}
