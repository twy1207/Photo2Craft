"""Turn reviewed GLB texture outlines into supported, recessed glass openings."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

import numpy as np
from PIL import Image
from pydantic import Field

from .feature_review import protect_through_air, through_apertures
from .mesh import PHOTO_FORMATS, REVIEW_FORMAT, build_from_grid, grid_coordinates, load_mesh, voxelize
from .model import Identifier, Model, Number
from .orthographic import CELL_PIXELS, FACADES, FACES, blocks_image, depth_image, mesh_texture_image
from .orthographic_review import cell_mask
from .surface_review import write_json
from .surfaces import mesh_depths
from .textures import texture_materials
from .topology import keeps_connections
from .windows import Outline, valid_outline


class GLBWindow(Model):
    id: Identifier
    direction: Literal['front', 'right', 'back', 'left']
    outline_xy: Outline


class GLBWindowPlan(Model):
    mesh_sha256: Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]
    extent: Annotated[int, Field(ge=16, le=64)]
    front_yaw: Number
    size: tuple[int, int, int]
    windows: list[GLBWindow] = Field(default_factory=list, max_length=64)


def wall_rim(mask):
    padded = np.pad(mask, 1)
    neighboring = padded[:-2, 1:-1] | padded[2:, 1:-1] | padded[1:-1, :-2] | padded[1:-1, 2:]
    return neighboring & ~mask


def opening_cells(window, original, depths, occupied, materials, protected_air, protected_blocks):
    face = FACES[window.direction]
    side = int(face.high)
    direction = -1 if face.high else 1
    view_depths = face.screen(depths[face.axis][side])
    mask = cell_mask(valid_outline(window.outline_xy), view_depths.shape)
    rows, cols = np.nonzero(mask)
    if len(rows) < 4 or np.ptp(rows) < 1 or np.ptp(cols) < 1:
        raise ValueError('window_too_small')

    levels = face.visible_levels(original)
    rim = wall_rim(mask)
    measured_rim = rim & np.isfinite(view_depths) & (levels >= 0)
    if measured_rim.sum() < max(4, .7 * rim.sum()) or not np.isfinite(view_depths[mask]).all():
        raise ValueError('insufficient_wall')

    wall_surface = np.median(view_depths[measured_rim])
    supported_rim = measured_rim & (np.abs(view_depths - wall_surface) <= 1)
    if supported_rim.sum() < .75 * measured_rim.sum():
        raise ValueError('ambiguous_wall_depth')
    wall_surface = np.median(view_depths[supported_rim])
    wall = int(np.clip(np.floor(wall_surface), 0, occupied.shape[face.axis] - 1))
    relative = (view_depths[mask] - wall_surface) * direction
    setback = np.median(relative)
    if setback < .15:
        raise ValueError('insufficient_glb_recess')

    glass_depth = wall + direction
    extent = occupied.shape[face.axis]
    if not 0 <= glass_depth < extent:
        raise ValueError('window_outside_grid')
    if np.any((relative < -1) | (relative > 2)):
        raise ValueError('window_crosses_wall_depth')

    pocket = np.zeros_like(occupied)
    for offset in (-1, 0, 1, 2, 3):
        depth = wall + offset * direction
        if 0 <= depth < extent:
            cells = face.cells(rows, cols, depth, occupied.shape)
            pocket[tuple(cells.T)] = True

    glass = face.cells(rows, cols, glass_depth, occupied.shape)
    rim_rows, rim_cols = np.nonzero(supported_rim & (levels == wall))
    rim_anchor = face.cells(rim_rows, rim_cols, wall, occupied.shape)
    rim_inner = face.cells(rim_rows, rim_cols, glass_depth, occupied.shape)
    attached = occupied[tuple(rim_anchor.T)] & ~occupied[tuple(rim_inner.T)]
    supports = rim_inner[attached]
    support_colors = materials[tuple(rim_anchor[attached].T)]
    placed = np.zeros_like(occupied)
    placed[tuple(glass.T)] = True
    placed[tuple(supports.T)] = True
    if np.any(placed & protected_air) or np.any((pocket | placed) & protected_blocks):
        raise ValueError('protected_air_or_overlap')

    result = (occupied & ~pocket) | placed
    visible = int(np.count_nonzero(face.visible_levels(result)[mask] == glass_depth))
    if visible < max(4, .25 * len(glass)):
        raise ValueError('foreground_blocks_window')
    if not keeps_connections(occupied, result):
        raise ValueError('window_breaks_connectivity')

    material_result = materials.copy()
    material_result[tuple(glass.T)] = 'glass'
    material_result[tuple(supports.T)] = support_colors
    evidence = {'wall_depth': wall, 'glass_depth': glass_depth, 'recess': round(float(setback), 3),
                'glass_blocks': len(glass), 'visible_glass_blocks': visible, 'glass_cells': glass.tolist(),
                'wall_support_blocks': len(supports)}
    return result, material_result, pocket & ~placed, placed, evidence


def glaze_visible_surface(window, occupied, depths, expected_depth, protected_blocks, *, mask=None):
    """Keep the mesh silhouette when an already verified opening cannot be cut safely."""
    face = FACES[window.direction]
    measured = face.screen(depths[face.axis][int(face.high)])
    levels = face.visible_levels(occupied)
    if mask is None:
        mask = cell_mask(valid_outline(window.outline_xy), measured.shape)
    supported = (mask & (levels >= 0) & (np.abs(measured - expected_depth) <= 2)
                 & (np.abs(measured - (levels + .5)) <= 1))
    rows, cols = np.nonzero(supported)
    if len(rows) < max(2, .6 * mask.sum()):
        return None
    cells = face.cells(rows, cols, levels[rows, cols], occupied.shape)
    if np.any(protected_blocks[tuple(cells.T)]):
        return None
    return cells


def suppress_thin_window_frames(occupied, depths, materials, windows, textures, *, protected=None):
    """Use the surrounding wall for trim thinner than the block that represents it."""
    trim_materials = ('black_concrete', 'gray_concrete', 'light_gray_concrete', 'stone_bricks', 'deepslate_tiles')
    changed = 0
    for direction in FACADES:
        texture = textures.get(direction)
        windows_here = [w for w in windows if w.get('status') == 'applied' and w['direction'] == direction]
        if texture is None or not windows_here:
            continue
        face = FACES[direction]
        depth = face.screen(depths[face.axis][int(face.high)])
        levels = face.visible_levels(occupied)
        rows, cols = np.nonzero((levels >= 0) & np.isfinite(depth))
        points = face.cells(rows, cols, levels[rows, cols], occupied.shape)
        visible = np.zeros(depth.shape, dtype=bool)
        visible[rows, cols] = True
        if protected is not None:
            visible[rows, cols] &= ~protected[tuple(points.T)]
        h, w = depth.shape
        pixels = np.asarray(texture).reshape(h, CELL_PIXELS, w, CELL_PIXELS, 3).transpose(0, 2, 1, 3, 4)
        for window in windows_here:
            pane = cell_mask(valid_outline(window['outline_xy']), depth.shape)
            if pane_cells := window.get('pane_cells'):
                pane[:] = False
                pane[tuple(np.asarray(pane_cells).T)] = True
            rim = wall_rim(pane)
            y, x = np.nonzero(wall_rim(pane | rim) & visible)
            if len(y) < 4:
                continue
            around = face.cells(y, x, levels[y, x], occupied.shape)
            names = materials[tuple(around.T)]
            counts = Counter(name for name in names if name != 'glass')
            if not counts:
                continue
            wall, count = counts.most_common(1)[0]
            if count < max(4, .6 * len(y)):
                continue
            same = names == wall
            wall_color = np.median(pixels[y[same], x[same]], axis=(0, 1, 2))
            wall_depth = np.median(depth[y[same], x[same]])
            y, x = np.nonzero(rim & visible & (np.abs(depth - wall_depth) <= .42))
            around = face.cells(y, x, levels[y, x], occupied.shape)
            names = materials[tuple(around.T)]
            wall_pixels = (np.abs(pixels[y, x] - wall_color).mean(axis=-1) < 38).mean(axis=(1, 2))
            recolor = (names != wall) & np.isin(names, trim_materials) & (wall_pixels >= .20)
            if recolor.any():
                if not changed:
                    materials = materials.copy()
                materials[tuple(around[recolor].T)] = wall
                changed += int(recolor.sum())
    return materials, changed


def apply_glb_windows(original, depths, materials, windows, *, base=None, surface_depths=None, surface_reasons=None,
                      surface_masks=None):
    occupied = (original if base is None else base).copy()
    protected_air = np.zeros_like(original)
    protected_blocks = occupied & (materials == 'glass')
    protect_through_air(protected_air, through_apertures(original, depths))
    records = []
    for window in windows:
        record = window.model_dump(mode='json')
        records.append(record)
        pane = (surface_masks or {}).get(window.id)
        reason = 'insufficient_visible_glb_surface'
        if pane is None:
            try:
                occupied, materials, air, placed, evidence = opening_cells(
                    window, original, depths, occupied, materials, protected_air, protected_blocks)
            except ValueError as error:
                reason = str(error)
            else:
                protected_air |= air
                protected_blocks |= placed
                record.update(status='applied', **evidence)
                continue
        record.update(status='held', reason=reason)
        if (surface_depths is not None and window.id in surface_depths and reason != 'invalid_window_outline'
                and (pane is not None or surface_reasons is None or reason in surface_reasons)):
            cells = glaze_visible_surface(window, occupied, depths, surface_depths[window.id],
                                          protected_blocks | protected_air, mask=pane)
            if cells is not None:
                materials = materials.copy()
                materials[tuple(cells.T)] = 'glass'
                protected_blocks[tuple(cells.T)] = True
                record.update(status='applied', method='surface', glass_blocks=len(cells),
                              visible_glass_blocks=len(cells), glass_cells=cells.tolist())
                del record['reason']
    return occupied, materials, records


def resize_projected_outline(outline, face, old_size, new_size, scale):
    axes = [face.across, face.up]
    before, after = np.asarray(old_size)[axes], np.asarray(new_size)[axes]
    reverse = np.array([face.reverse_across, face.reverse_up])
    points = np.asarray(outline) * before / 1000
    points = np.where(reverse, before - points, points) * scale
    points = np.where(reverse, after - points, points)
    return np.rint(1000 * np.clip(points / after, 0, 1)).astype(int).tolist()


def reapply_reviewed_windows(reference, mesh_digest, front_yaw, extent, original, depths, base, materials):
    report = json.loads(reference.read_bytes())
    if report.get('mesh_sha256') != mesh_digest or report.get('front_yaw') != front_yaw % 360:
        return base, materials, {}
    scale = extent / report['extent']
    windows, surface_depths = [], {}
    for record in report.get('windows', {}).get('applied', []):
        outline = record.get('outline_xy') or record.get('view_outline_xy')
        face = FACES.get(record.get('direction'))
        if outline is None or face is None:
            continue
        outline = resize_projected_outline(outline, face, report['size'], original.shape, scale)
        window = GLBWindow(id=record['id'].lower(), direction=record['direction'], outline_xy=outline)
        windows.append(window)
        level = record.get('wall_depth', record.get('depth', record.get('glass_depth')))
        if type(level) is int:
            surface_depths[window.id] = (level + .5) * scale
    if not windows:
        return base, materials, {}
    final, colors, records = apply_glb_windows(original, depths, materials, windows, base=base,
                                                surface_depths=surface_depths)
    applied = [record for record in records if record['status'] == 'applied']
    held = [record for record in records if record['status'] == 'held']
    return final, colors, {'glb_inferred_count': len(applied), 'applied': applied, 'held': held}


def review_glb_windows(mesh: Path, out: Path, *, photo=None, windows=None, extent=48, front_yaw=0):
    out = out.resolve()
    if out.exists():
        raise ValueError('새 출력 폴더를 지정해 주세요.')
    model = load_mesh(mesh, materials=True)
    positions, grid = grid_coordinates(model.vertices, front_yaw, extent)
    original = voxelize(positions, model.faces, grid.size)
    depths = mesh_depths(positions, model.faces, grid.size)
    sampled = texture_materials(model, positions, grid.size)
    materials = np.full(original.shape, 'white_concrete', dtype='<U19') if sampled is None else sampled
    inputs = {'mesh_sha256': sha256(mesh.read_bytes()).hexdigest(), 'extent': extent, 'front_yaw': front_yaw % 360,
              'size': tuple(map(int, grid.size))}
    plan = GLBWindowPlan(**inputs)
    if windows is not None:
        plan = GLBWindowPlan.model_validate_json(windows.read_text(encoding='utf-8-sig'))
        if plan.model_dump(exclude={'windows'}) != inputs:
            raise ValueError('창 윤곽을 기록한 GLB와 격자 설정이 현재 입력과 일치해야 합니다.')
        if len({window.id for window in plan.windows}) != len(plan.windows):
            raise ValueError('창마다 서로 다른 ID를 지정해 주세요.')
        if plan.windows and sampled is None:
            raise ValueError('창 보정에 텍스처가 있는 GLB를 지정해 주세요.')

    occupied, painted, records = apply_glb_windows(original, depths, materials, plan.windows)
    before = build_from_grid(original, materials)
    after = build_from_grid(occupied, painted)
    applied = [record for record in records if record['status'] == 'applied']
    held = [record for record in records if record['status'] == 'held']
    photo_name = None
    if photo is not None:
        with Image.open(photo) as image:
            extension = PHOTO_FORMATS.get(image.format)
            if extension is None:
                raise ValueError('원본 사진은 JPEG, PNG, WebP로 지정해 주세요.')
            image.verify()
        photo_name = f'photo.{extension}'

    report = {**inputs, 'format': REVIEW_FORMAT, 'photo': photo_name, 'views': [],
              'texture_sampled': sampled is not None, 'before_count': len(before.blocks), 'after_count': len(after.blocks),
              'windows': {'glb_inferred_count': len(applied), 'applied': applied, 'held': held},
              'correction': {'added': int((occupied & ~original).sum()), 'removed': int((original & ~occupied).sum())}}
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.glb-windows-', dir=out.parent) as temporary:
        stage = Path(temporary) / 'result'
        ortho = stage / 'orthographic'
        ortho.mkdir(parents=True)
        for name in FACADES:
            face = FACES[name]
            image = mesh_texture_image(model, positions, grid.size, face)
            if image is not None:
                image.save(ortho / f'{name}-texture.png')
            depth_image(depths[face.axis][int(face.high)], face, grid.size).save(ortho / f'{name}-depth.png')
            blocks_image(original, materials, face).save(ortho / f'{name}-before.png')
            blocks_image(occupied, painted, face).save(ortho / f'{name}-after.png')
        if photo_name:
            copyfile(photo, stage / photo_name)
        write_json(stage / 'window-plan.json', plan.model_dump(mode='json'))
        write_json(stage / 'blocks-before.json', before.as_dict())
        write_json(stage / 'blocks.json', after.as_dict())
        write_json(stage / 'mesh-review.json', report)
        stage.rename(out)
    print(f'GLB 창 {len(applied)}곳 적용 · {len(held)}곳 보류 · 블록 {len(before.blocks):,} → {len(after.blocks):,}개')
