"""Voxelize a GLB surface using triangle–unit-cube intersection."""
from dataclasses import dataclass
from hashlib import sha256
from math import cos, isfinite, radians, sin
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image

from .clay import RADIUS, render_local_views, review_clay
from .compile import Build
from .floor import apply_floor_plan
from .posts import measured_posts, repeated_post_rows, thin_post_rows
from .surfaces import exposed_levels, hollow_interior, mesh_depths, protect_even_faces, regularize_surfaces
from .trellis import verify_glb

EPSILON = 1e-8
CANDIDATES_PER_BATCH = 65_536
REVIEW_FORMAT = "photo2craft-mesh-review-v1"
PHOTO_FORMATS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}


@dataclass(frozen=True)
class BlockGrid:
    rotation: np.ndarray
    minimum: np.ndarray
    scale: float
    size: np.ndarray

    def world_points(self, points):
        return (points / self.scale + self.minimum) @ self.rotation.T

    def viewer_target(self):
        origin = -self.minimum * self.scale
        width, _, depth = self.size
        return [float(origin[0] - width / 2), float(origin[1]), float(depth / 2 - origin[2])]


def grid_coordinates(vertices, front_yaw, extent):
    if not 16 <= extent <= 96:
        raise ValueError("블록 크기는 16부터 96 사이로 지정해 주세요.")
    if not isfinite(front_yaw):
        raise ValueError("정면 각도는 유한한 숫자로 지정해 주세요.")
    angle = radians(front_yaw % 360)
    c, s = cos(angle), sin(angle)
    rotation = np.array([[c, 0, -s], [0, 1, 0], [-s, 0, -c]])
    oriented = vertices @ rotation
    minimum = oriented.min(axis=0)
    oriented -= minimum
    longest = oriented.max()
    if not isfinite(longest) or longest <= EPSILON:
        raise ValueError("GLB에 사용할 수 있는 크기가 없습니다.")
    scale = extent / longest
    positions = oriented * scale
    size = np.clip(np.ceil(positions.max(axis=0) - EPSILON).astype(int), 1, extent)
    return positions, BlockGrid(rotation, minimum, float(scale), size)


def axis_overlaps(triangles, axes):
    # The radius of a centered unit cube projected onto each axis.
    radius = 0.5 * np.abs(axes).sum(axis=1)
    projections = np.einsum("tvc,tc->tv", triangles, axes)
    return ((projections.min(axis=1) <= radius + EPSILON) &
            (projections.max(axis=1) >= -radius - EPSILON))


def triangle_cube_overlap(triangles, edges, normals):
    # Grid bounds already check the three cube axes.
    keep = axis_overlaps(triangles, normals)
    for edge in np.moveaxis(edges, 1, 0):
        for cube_axis in np.eye(3):
            keep &= axis_overlaps(triangles, np.cross(edge, cube_axis))
    return keep


def voxelize(vertices, faces, shape):
    occupied = np.zeros(tuple(shape), dtype=bool)
    for cells, _ in triangle_hits(vertices, faces, shape):
        occupied[tuple(cells.T)] = True
    return occupied


def triangle_hits(vertices, faces, shape):
    triangles = vertices[faces]
    edges = np.roll(triangles, -1, axis=1) - triangles
    normals = np.cross(edges[:, 0], edges[:, 1])
    valid = (normals * normals).sum(axis=1) > EPSILON**2
    face_ids = np.flatnonzero(valid)
    triangles, edges, normals = triangles[valid], edges[valid], normals[valid]

    lower = np.clip(np.floor(triangles.min(axis=1)).astype(int), 0, shape - 1)
    upper = np.clip(np.floor(triangles.max(axis=1)).astype(int), 0, shape - 1)
    sizes = upper - lower + 1
    counts = sizes.prod(axis=1)
    offsets = np.concatenate(([0], np.cumsum(counts)))
    first = 0
    while first < len(triangles):
        stop = np.searchsorted(offsets, offsets[first] + CANDIDATES_PER_BATCH, side="right") - 1
        stop = min(len(triangles), max(first + 1, stop))
        indices = np.repeat(np.arange(first, stop), counts[first:stop])
        local_index = np.arange(offsets[first], offsets[stop]) - offsets[indices]
        y_size, z_size = sizes[indices, 1], sizes[indices, 2]
        cells = lower[indices] + np.column_stack((
            local_index // (y_size * z_size),
            (local_index // z_size) % y_size,
            local_index % z_size,
        ))
        centered = triangles[indices] - (cells + 0.5)[:, None, :]
        hits = triangle_cube_overlap(centered, edges[indices], normals[indices])
        yield cells[hits], face_ids[indices[hits]]
        first = stop


def build_from_grid(occupied, materials=None):
    points = [tuple(point) for point in np.argwhere(occupied).tolist()]
    if not points:
        raise ValueError("GLB에서 채워진 블록을 찾지 못했습니다.")
    blocks = (dict.fromkeys(points, 'white_concrete') if materials is None
              else {point: str(materials[point]) for point in points})
    return Build(blocks, dict.fromkeys(points, 'mesh'), {}, [])


def load_mesh(path, *, materials=False):
    import trimesh

    verify_glb(path)
    try:
        mesh = trimesh.load_scene(path, process=False, skip_materials=not materials).to_mesh()
    except (TypeError, ValueError, IndexError, KeyError, OSError) as exc:
        raise ValueError(f"GLB 삼각형을 읽지 못했습니다 ({type(exc).__name__}).") from None
    if not len(mesh.faces) or not np.isfinite(mesh.vertices).all():
        raise ValueError("GLB에 유효한 삼각형이 없습니다.")
    return mesh


def load_geometry(path):
    mesh = load_mesh(path)
    return mesh.vertices, mesh.faces


def review_vertices(vertices, *, local_views):
    if not local_views:
        return vertices
    radius = np.linalg.norm(vertices, axis=1).max()
    if .25 <= radius < RADIUS - .1:
        return vertices
    centered = vertices - (vertices.min(axis=0) + vertices.max(axis=0)) / 2
    radius = np.linalg.norm(centered, axis=1).max()
    return centered * (.85 / radius) if radius > EPSILON else vertices


def polish_blocks(original, depths, vertices, faces, grid, clay_paths, front_yaw, *, floor_plan=None):
    from .feature_review import protect_through_air, through_apertures

    protected = protect_even_faces(original, depths) if clay_paths else None
    trimmed, clay = review_clay(original, grid, vertices, faces, clay_paths, front_yaw, protected=protected)
    protected_air = np.zeros_like(original)
    protect_through_air(protected_air, through_apertures(original, depths))
    final, stages = regularize_surfaces(trimmed, depths, contact=exposed_levels(original, 1, 0),
                                       excluded=original & ~trimmed, protected_air=protected_air)
    surface = {"stages": stages, "added": int(np.count_nonzero(final & ~trimmed)),
               "removed": int(np.count_nonzero(trimmed & ~final))}
    floor_report = {}
    if floor_plan is not None:
        final, floor_report['floor_correction'] = apply_floor_plan(final, original, depths, floor_plan)
    return final, {
        **clay,
        **floor_report,
        "correction": {
            "added": int(np.count_nonzero(final & ~original)),
            "removed": int(np.count_nonzero(original & ~final)),
        },
        "surface": surface,
    }


def polish_shell(original, occupied, depths, colors, protected):
    from .outline import refine_outline

    blocks = build_from_grid(occupied, colors).blocks
    outlined, report = refine_outline(original, occupied, depths, blocks, protected=protected)
    shell = occupied.copy()
    for point in blocks.keys() - outlined.keys():
        shell[point] = False
    for point in outlined.keys() - blocks.keys():
        shell[point] = True
        if colors is not None:
            colors[point] = outlined[point]
    hollow = hollow_interior(shell, depths, protected)
    return hollow, report, int((shell & ~hollow).sum())


def clay_images(clay):
    clay_paths = {}
    if clay is not None:
        if not clay.is_dir():
            raise ValueError("Clay 이미지 폴더를 찾지 못했습니다.")
        for index in range(8):
            for name in (f"view-{index:02d}.jpg", f"clay-{index}.jpg"):
                path = clay / name
                if path.is_file():
                    clay_paths[index] = path
                    break
        if not clay_paths:
            raise ValueError("Clay 폴더에서 비교할 JPEG를 찾지 못했습니다.")
    return clay_paths


def write_review(mesh: Path, out: Path, *, photo=None, clay=None, front_yaw=0, extent=48, regularize_posts=False,
                 floor_plan=None, window_reference=None, detail_reference=None, wall_reference=None):
    from .glb_features import apply_detected_features, inspect_facades
    from .glb_windows import reapply_reviewed_windows, suppress_thin_window_frames
    from .material_cleanup import clean_texture
    from .orthographic import FACES, mesh_texture_image
    from .part_materials import unify_part_materials
    from .spot_cleanup import protected_cells, surface_color_spots
    from .textures import final_materials, sample_texture

    if out.exists():
        raise ValueError("새 출력 폴더를 지정해 주세요.")
    model = load_mesh(mesh, materials=True)
    vertices, faces = review_vertices(model.vertices, local_views=clay is None), model.faces
    positions, grid = grid_coordinates(vertices, front_yaw, extent)
    original = voxelize(positions, faces, grid.size)
    depths = mesh_depths(positions, faces, grid.size)
    sampled = sample_texture(model, positions, grid.size)
    posts = list(measured_posts(original, positions, faces, extent=extent)) if sampled is not None or regularize_posts else []
    post_rows = repeated_post_rows(posts)
    raw_materials, materials, material_changes = None, None, {}
    features, protected, projections = [], None, {}
    if sampled is not None:
        features, protected, projections = inspect_facades(
            model, positions, original, depths, panes_only=window_reference is not None,
        )
        if top := mesh_texture_image(model, positions, grid.size, FACES['top'], include_opacity=True):
            projections['top'] = top
        feature_textures = {direction: image for direction, (image, _) in projections.items()}
        raw_materials, materials, material_changes = clean_texture(
            original, depths, sampled, protected=protected, facade_textures=feature_textures,
        )
    mesh_digest = sha256(mesh.read_bytes()).hexdigest()
    original_build = build_from_grid(original, raw_materials)
    photo_name = None
    if photo is not None:
        with Image.open(photo) as image:
            extension = PHOTO_FORMATS.get(image.format)
            if extension is None:
                raise ValueError("원본 사진은 JPEG, PNG, WebP로 지정해 주세요.")
            image.verify()
        photo_name = f"photo.{extension}"

    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".voxelize-", dir=out.parent) as work:
        stage = Path(work) / "review"
        stage.mkdir()
        if clay is None:
            clay_paths = render_local_views(vertices, faces, stage / "clay")
        else:
            clay_paths = clay_images(clay)
            (stage / "clay").mkdir()
            for index, source in clay_paths.items():
                copyfile(source, stage / "clay" / f"view-{index:02d}.jpg")
        polished, comparison = polish_blocks(original, depths, vertices, faces, grid, clay_paths, front_yaw,
                                             floor_plan=floor_plan)
        if material_changes:
            comparison['material_cleanup'] = material_changes
        if regularize_posts:
            polished, comparison['posts'] = thin_post_rows(polished, post_rows)
        colors = final_materials(materials, original, polished, (), {}) if np.any(polished != original) else materials
        checked_windows = []
        if window_reference is not None and colors is not None:
            polished, colors, windows = reapply_reviewed_windows(
                window_reference, mesh_digest, front_yaw, extent, original, depths, polished, colors,
            )
            if windows:
                comparison['windows'] = windows
                checked_windows.extend(windows['applied'])
        if features:
            polished, colors = apply_detected_features(original, depths, polished, colors, features, projections)
            comparison['automatic_features'] = features
            checked_windows.extend(feature for feature in features if feature['kind'] == 'window')
        if detail_reference is not None and colors is not None:
            from .glb_details import apply_reviewed_details

            colors, comparison['surface_details'] = apply_reviewed_details(
                detail_reference, mesh_digest, front_yaw, extent, model, positions, polished, depths, colors,
            )
        locked = np.zeros_like(polished)
        if colors is not None:
            details = [feature for feature in features if feature['kind'] != 'window']
            protected = np.zeros_like(polished)
            for detail in details + comparison.get('surface_details', []):
                if detail['status'] == 'applied':
                    protected[tuple(np.asarray(detail['cells']).T)] = True
            if wall_reference is not None:
                from .wall_material_review import reapply_reviewed_wall_materials

                colors, comparison['reviewed_wall_materials'] = reapply_reviewed_wall_materials(
                    wall_reference, mesh_digest, front_yaw, extent, original, polished, depths, colors,
                    feature_textures, protected,
                )
            parts_protected = protected.copy()
            for region in comparison.get('reviewed_wall_materials', []):
                if region['changed']:
                    parts_protected[tuple(np.asarray(region['cells']).T)] = True
            colors, part_changes = unify_part_materials(
                original, polished, depths, sampled, colors, projections, parts_protected, posts, post_rows,
            )
            if any(part_changes.values()):
                comparison['part_materials'] = part_changes
            colors, frames = suppress_thin_window_frames(
                polished, depths, colors, checked_windows, feature_textures, protected=protected,
            )
            if frames:
                comparison['window_frame_cleanup'] = frames
            if post_rows and not regularize_posts:
                polished, post_report = thin_post_rows(
                    polished, post_rows, protected=parts_protected | np.isin(colors, ('glass', 'oak_leaves')),
                )
                if post_report['removed']:
                    comparison['posts'] = post_report
            locked = parts_protected | np.isin(colors, ('glass', 'oak_leaves'))
            for point in protected_cells(comparison):
                locked[point] = True
        polished, comparison['outline'], inside = polish_shell(original, polished, depths, colors, locked)
        if inside:
            comparison['interior'] = {'removed': inside}
        if colors is not None:
            spots = surface_color_spots(polished, colors, depths, sampled, feature_textures, locked)['normal']
            for point, material in spots.items():
                colors[point] = material
            if spots:
                comparison['shadow_spots'] = {'recolored': len(spots)}
        comparison['correction'] = {'added': int((polished & ~original).sum()),
                                    'removed': int((original & ~polished).sum())}
        final_build = original_build
        if colors is not raw_materials or any(comparison['correction'].values()):
            final_build = build_from_grid(polished, colors)
        report = {
            "format": REVIEW_FORMAT,
            "mesh_sha256": mesh_digest,
            "extent": extent,
            "front_yaw": front_yaw % 360,
            "size": grid.size.tolist(),
            "photo": photo_name,
            "before_count": len(original_build.blocks),
            "after_count": len(final_build.blocks),
            "texture_sampled": materials is not None,
            "view_source": "local_glb" if clay is None else "provided_clay",
            **comparison,
        }
        documents = {"blocks.json": final_build.as_dict(), "blocks-before.json": original_build.as_dict(),
                     "mesh-review.json": report}
        if photo_name:
            copyfile(photo, stage / photo_name)
        for name, data in documents.items():
            (stage / name).write_text(json.dumps(data, ensure_ascii=False) + "\n", encoding="utf-8")
        stage.rename(out)
    print(f"블록 {report['before_count']:,} → {report['after_count']:,}개 - {out}")
