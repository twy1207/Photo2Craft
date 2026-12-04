"""Compare voxel silhouettes with the original TRELLIS.2 Clay cameras."""
from math import cos, radians, sin, tan

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

from .topology import trim_connected

RESOLUTION = 256
RADIUS = 2
FOV = 36
ELEVATION = 20
MIN_ALIGNMENT = .9
MAX_COVERAGE_LOSS = .003


def camera_axes(yaw):
    # GLB export maps TRELLIS (x, y, z) to (x, z, -y).
    a, b = radians(yaw), radians(ELEVATION)
    direction = np.array([sin(a) * cos(b), sin(b), cos(a) * cos(b)])
    right = np.array([cos(a), 0, -sin(a)])
    return direction, right, np.cross(direction, right)


def clay_yaw(view):
    return (196 - 45 * view) % 360


def project(points, yaw):
    direction, right, up = camera_axes(yaw)
    focal = RESOLUTION / (2 * tan(radians(FOV / 2)))
    factor = focal / (RADIUS - points @ direction)
    return RESOLUTION / 2 + np.stack((points @ right, -points @ up), axis=-1) * factor[..., None]


def raster_mask(polygons):
    image = Image.new("1", (RESOLUTION, RESOLUTION))
    draw = ImageDraw.Draw(image)
    for polygon in np.rint(polygons).astype(int).tolist():
        draw.polygon([tuple(point) for point in polygon], fill=1)
    return np.asarray(image)


def clay_mask(path):
    with Image.open(path, formats=["JPEG"]) as image:
        gray = image.convert("L").resize((RESOLUTION, RESOLUTION), Image.Resampling.LANCZOS)
    foreground = gray.point(lambda value: 255 if value > 24 else 0)
    # Only the background connected to the border counts as outside the silhouette.
    marked = ImageOps.expand(foreground, border=1, fill=0)
    ImageDraw.floodfill(marked, (0, 0), 128)
    return np.asarray(marked)[1:-1, 1:-1] != 128


def render_local_views(vertices, faces, directory):
    """Render shaded GLB references using the same cameras as the block viewer."""
    if np.linalg.norm(vertices, axis=1).max() >= RADIUS - .1:
        raise ValueError('로컬 미리보기에는 TRELLIS.2 카메라에 맞는 GLB가 필요합니다.')
    triangles = vertices[faces]
    normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
    centers = triangles.mean(axis=1)
    directory.mkdir()
    paths = {}
    for index in range(8):
        yaw = clay_yaw(index)
        camera, right, up = camera_axes(yaw)
        light = camera * .62 + up * .64 - right * .23
        light /= np.linalg.norm(light)
        brightness = (102 + 143 * np.maximum(normals @ light, 0)).astype(int)
        order = np.argsort(centers @ camera, kind='stable')
        polygons = np.rint(2 * project(vertices, yaw)).astype(int)[faces[order]]
        image = Image.new('L', (2 * RESOLUTION, 2 * RESOLUTION))
        draw = ImageDraw.Draw(image)
        for points, shade in zip(polygons.tolist(), brightness[order].tolist()):
            draw.polygon([tuple(point) for point in points], fill=shade)
        path = directory / f'view-{index:02d}.jpg'
        image.save(path, quality=94)
        paths[index] = path
    return paths


def surface_quads(occupied):
    return np.concatenate([quads for _, _, _, quads in exposed_quads(occupied)])


def exposed_quads(occupied):
    padded = np.pad(occupied, 1)
    for axis in range(3):
        other_axes = [i for i in range(3) if i != axis]
        for side in (0, 1):
            neighbor = [slice(1, -1)] * 3
            neighbor[axis] = slice(2, None) if side else slice(None, -2)
            exposed = np.argwhere(occupied & ~padded[tuple(neighbor)])
            offsets = np.zeros((4, 3), dtype=int)
            offsets[:, axis] = side
            offsets[:, other_axes] = [[0, 0], [1, 0], [1, 1], [0, 1]]
            yield axis, side, exposed, exposed[:, None, :] + offsets


def projected_faces(occupied, grid, yaw):
    """Visible face records and their projected corners, in drawing order."""
    camera, _, _ = camera_axes(yaw)
    records, polygons, shades = [], [], []
    for axis, side, cells, quads in exposed_quads(occupied):
        world = grid.world_points(quads)
        normal = grid.rotation[axis] * (1 if side else -1)
        facing = (RADIUS * camera - world.mean(axis=1)) @ normal > 0
        polygons.append(world[facing])
        records.append(np.column_stack((np.tile([axis, side], (int(facing.sum()), 1)), cells[facing])))
        shades.extend([abs(normal @ camera)] * int(facing.sum()))
    world = np.concatenate(polygons)
    order = np.argsort(world.mean(axis=1) @ camera, kind='stable')
    return (np.concatenate(records)[order], project(world[order], yaw), np.asarray(shades)[order])


def overlap(target, actual):
    intersection = np.count_nonzero(target & actual)
    union = np.count_nonzero(target | actual)
    return float(intersection / union) if union else 0.0


def clay_alignment(grid, vertices, faces, paths, front_yaw):
    result = {"views": []}
    if not paths:
        return result, []
    if np.linalg.norm(vertices, axis=1).max() >= RADIUS - .1:
        raise ValueError("Clay와 비교하려면 같은 생성에서 받은 TRELLIS.2 GLB를 지정해 주세요.")

    result["camera"] = {"target": grid.viewer_target(), "radius": RADIUS * grid.scale, "fov": FOV}
    matched = []
    for index, path in paths.items():
        yaw = clay_yaw(index)
        target = clay_mask(path)
        mesh_mask = raster_mask(project(vertices, yaw)[faces])
        fit = overlap(target, mesh_mask)
        view = {"index": index, "yaw": (yaw - front_yaw) % 360, "elevation": ELEVATION,
                "alignment": round(fit, 4), "matched": fit >= MIN_ALIGNMENT}
        result["views"].append(view)
        if view["matched"]:
            matched.append((yaw, target, view))

    result["aligned_views"] = len(matched)
    return result, matched


def review_clay(original, grid, vertices, faces, paths, front_yaw, *, protected=None):
    result, matched = clay_alignment(grid, vertices, faces, paths, front_yaw)
    result["removed"] = 0
    if len(matched) < 2:
        return original, result
    points = np.argwhere(original)
    centers = grid.world_points(points + .5)
    votes = np.zeros(len(points), dtype=np.uint8)
    for yaw, target, _ in matched:
        expanded = Image.fromarray(target.astype(np.uint8) * 255).filter(ImageFilter.MaxFilter(3))
        expanded = np.pad(np.asarray(expanded) > 0, 1)
        pixels = np.clip(np.floor(project(centers, yaw)).astype(int), -1, RESOLUTION) + 1
        votes += ~expanded[pixels[:, 1], pixels[:, 0]]
    outside = points[votes >= 2]
    if protected is not None:
        outside = outside[~protected[tuple(outside.T)]]
    if not len(outside) or len(outside) == len(points):
        return original, result

    candidate = trim_connected(original, outside)
    removed = int(np.count_nonzero(original & ~candidate))
    if not removed:
        return original, result
    before_faces = grid.world_points(surface_quads(original))
    after_faces = grid.world_points(surface_quads(candidate))
    before_scores, after_scores, losses = [], [], []
    for yaw, target, view in matched:
        before_mask = raster_mask(project(before_faces, yaw))
        after_mask = raster_mask(project(after_faces, yaw))
        before_scores.append(overlap(target, before_mask))
        after_scores.append(overlap(target, after_mask))
        losses.append(np.count_nonzero(target & before_mask & ~after_mask) / np.count_nonzero(target))
    accepted = sum(after_scores) > sum(before_scores) and max(losses) <= MAX_COVERAGE_LOSS
    for (_, _, view), before_score, after_score in zip(matched, before_scores, after_scores):
        view["before_iou"] = round(before_score, 4)
        view["after_iou"] = round(after_score if accepted else before_score, 4)
    if accepted:
        result["removed"] = removed
        return candidate, result
    return original, result
