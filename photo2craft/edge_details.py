"""Matched Clay and voxel close-ups for individual straight-edge candidates."""

from itertools import product

import numpy as np
from PIL import Image, ImageDraw, ImageOps

from .clay import RESOLUTION, camera_axes, clay_yaw, project
from .refine import numbered_view
from .windows import visible_face_ids


PANEL_SIZE = (228, 164)
HIGHLIGHT = (250, 82, 97)
BLOCK_CORNERS = np.array(list(product((0, 1), repeat=3)))


def cell_pixels(occupied, grid, yaw):
    """Map visible pixels to voxel indices, with index zero reserved for background."""
    ids, faces = visible_face_ids(occupied, grid, yaw)
    cells = np.ravel_multi_index(faces[1:, 2:].T, occupied.shape) + 1
    pixels = np.r_[0, cells][ids]
    return pixels, np.bincount(pixels.ravel(), minlength=occupied.size + 1)


def candidate_details(stage, report, occupied, marked, grid, gaps, colors):
    if not gaps:
        return []
    photo = None
    if report.get('photo'):
        with Image.open(stage / report['photo']) as image:
            photo = ImageOps.pad(image.convert('RGB'), PANEL_SIZE, color='#1a1f26')
    aligned = {view['index'] for view in report['views'] if view.get('matched')}
    clay = {}
    for view in report['views']:
        index = view['index']
        with Image.open(stage / 'clay' / f'view-{index:02d}.jpg') as image:
            clay[index] = image.convert('RGB').resize((RESOLUTION, RESOLUTION), Image.Resampling.LANCZOS)

    projections = [cell_pixels(marked, grid, clay_yaw(view)) for view in range(8)]
    context = {}
    details = []
    folder = stage / 'edge-details'
    folder.mkdir()
    for number, gap in enumerate(gaps, 1):
        cells = np.array(gap.cells)
        keys = np.ravel_multi_index(cells.T, occupied.shape) + 1
        scores = [int(counts[keys].sum()) for _, counts in projections]
        normal = grid.rotation[gap.axis] * (1 if gap.side else -1)
        view = max(range(8), key=lambda index: (
            scores[index] > 0, index in aligned, index in clay, scores[index],
            float(camera_axes(clay_yaw(index))[0] @ normal),
        ))
        yaw = clay_yaw(view)
        if view not in context:
            context[view] = numbered_view(occupied, [], grid, yaw, materials=colors)[0]
        before = context[view]
        points = project(grid.world_points(cells[:, None] + BLOCK_CORNERS), yaw).reshape(-1, 2)
        low, high = points.min(axis=0), points.max(axis=0)
        crop = crop_window(low, high)
        highlighted = np.array(before)
        highlighted[np.isin(projections[view][0], keys)] = HIGHLIGHT
        proposed = mark_box(Image.fromarray(highlighted), low, high)
        shown = 'Candidate' if scores[view] else 'Projected location only'
        panels = [('Blocks before', zoom(before, crop)), (f'{number:03d} | {shown}', zoom(proposed, crop))]
        if view in clay:
            label = f'Clay {view:02d}' if view in aligned else f'Clay {view:02d} (unverified alignment)'
            panels.insert(0, (label, zoom(clay[view], crop)))
        if photo is not None:
            panels.insert(0, ('Source photo (context)', photo))
        path = folder / f'{number:03d}.jpg'
        write_panels(path, panels)
        details.append({'image': path.relative_to(stage).as_posix(), 'view': view, 'aligned_clay': view in aligned,
                        'visible_pixels': scores[view]})
    return details


def crop_window(low, high):
    ratio = PANEL_SIZE[0] / PANEL_SIZE[1]
    width = min(RESOLUTION, max(60, float(high[0] - low[0]) + 28, (float(high[1] - low[1]) + 22) * ratio))
    size = np.rint([width, width / ratio]).astype(int)
    corner = np.clip(np.rint((low + high - size) / 2).astype(int), 0, RESOLUTION - size)
    return (*map(int, corner), *map(int, corner + size))


def mark_box(image, low, high):
    draw = ImageDraw.Draw(image)
    draw.rectangle((*np.floor(low - 2).astype(int).tolist(), *np.ceil(high + 2).astype(int).tolist()),
                   outline=HIGHLIGHT)
    return image


def zoom(image, crop):
    return image.crop(crop).resize(PANEL_SIZE, Image.Resampling.NEAREST)


def write_panels(path, panels):
    width, height = panels[0][1].size
    image = Image.new('RGB', (width * len(panels), height + 24), '#1a1f26')
    draw = ImageDraw.Draw(image)
    for index, (caption, panel) in enumerate(panels):
        left = width * index
        image.paste(panel, (left, 24))
        draw.text((left + 8, 5), caption, fill='white')
    image.save(path, quality=94)
