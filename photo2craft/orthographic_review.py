"""Photo-first correction using grid-aligned views of the GLB."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from shutil import copy2, copytree
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

import numpy as np
from PIL import Image, ImageDraw, ImageOps
from pydantic import Field, StrictInt, field_validator, model_validator

from .analyze import read_plan
from .mesh import REVIEW_FORMAT, build_from_grid
from .model import Identifier, Model
from .orthographic import CELL_PIXELS, FACADES, FACES, blocks_image, depth_image
from .photo_review import WindowPolygon, image_part, numbered_source, request_review_stage
from .surface_review import draft_materials, load_grid, write_json
from .wall_atlas import (detect_walls, label_point, save_wall_maps, shared_edge_candidates,
                         tint_mask, wall_tag)
from .windows import Point, project_outline, valid_outline, wall_projection, within

JOB_FORMAT = 'photo2craft-orthographic-review-v1'
RESPONSE_FORMAT = 'photo2craft-orthographic-response-v1'
WallDirection = Literal['front', 'right', 'back', 'left']
Landmarks = Annotated[list[Point], Field(min_length=3, max_length=4)]


class PhotoFeature(Model):
    kind: Literal['window', 'door', 'opening', 'wall', 'post', 'roof', 'foundation', 'step']
    facade: Identifier | None
    photo_outline_xy: WindowPolygon
    shape: Literal['rectangle', 'arched', 'triangular', 'irregular'] | None = None

    @field_validator('kind', 'shape', mode='before')
    @classmethod
    def normalize_labels(cls, value, info):
        if not isinstance(value, str):
            return value
        label = value.strip().lower()
        aliases = (
            {'windows': 'window', 'doors': 'door', 'openings': 'opening', 'walls': 'wall',
             'posts': 'post', 'column': 'post', 'columns': 'post', 'roofs': 'roof',
             'foundations': 'foundation', 'steps': 'step'}
            if info.field_name == 'kind' else
            {'rectangular': 'rectangle', 'arch': 'arched', 'triangle': 'triangular', 'polygonal': 'irregular'}
        )
        return aliases.get(label, label)


class PhotoFeatures(Model):
    features: list[PhotoFeature] = Field(max_length=80)


class FacadeMatch(Model):
    facade: Identifier
    direction: WallDirection
    depth: Annotated[StrictInt, Field(ge=0, le=63)]
    photo_points: Landmarks
    view_points: Landmarks
    photo_check: Point | None = None
    view_check: Point | None = None

    @model_validator(mode='after')
    def paired_points(self):
        if len(self.photo_points) != len(self.view_points):
            raise ValueError('사진과 정투영의 대응점 개수가 다릅니다.')
        if (self.photo_check is None) != (self.view_check is None):
            raise ValueError('추가 검증점은 사진과 정투영에 함께 지정해 주세요.')
        return self


class Matches(Model):
    walls: list[FacadeMatch] = Field(max_length=12)

    @model_validator(mode='after')
    def one_match_per_facade(self):
        if len({match.facade for match in self.walls}) != len(self.walls):
            raise ValueError('같은 사진 외벽의 대응이 여러 개입니다.')
        return self


def hash_file(path):
    return sha256(path.read_bytes()).hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def save_photo(path, out):
    with Image.open(path) as source:
        picture = ImageOps.exif_transpose(source).convert('RGB')
        picture.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
        picture.save(out, quality=95)


def prepare_orthographic(mesh, out, *, photo, extent, front_yaw):
    if out.exists():
        raise ValueError('새 검토 폴더를 지정해 주세요.')
    _, _, grid, original, depths, _ = load_grid(mesh, extent, front_yaw)
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.ortho-review-', dir=out.parent) as temporary:
        stage = Path(temporary) / 'review'
        directions = stage / 'orthographic'
        directions.mkdir(parents=True)
        copy2(mesh, stage / 'model.glb')
        save_photo(photo, stage / 'photo.jpg')
        for name, face in FACES.items():
            depth = depths[face.axis][int(face.high)]
            depth_image(depth, face, grid.size).save(directions / f'{name}.png')
        write_wall_map(stage, original, depths, detect_walls(original, depths))
        inputs = {
            'mesh_sha256': hash_file(stage / 'model.glb'),
            'photo_sha256': hash_file(stage / 'photo.jpg'),
            'extent': extent,
            'front_yaw': front_yaw % 360,
            'views': {name: hash_file(directions / f'{name}.png') for name in FACES},
        }
        write_json(stage / 'review.json', {
            'format': JOB_FORMAT, 'inputs': inputs, 'size': grid.size.tolist(),
            'wall_candidates': {name: FACES[name].wall_candidates(original) for name in FACADES},
        })
        stage.rename(out)
    print(f'6방향 정투영과 원본 사진 준비 - {out}')


def check_inputs(directory, inputs):
    expected = {
        'mesh_sha256': hash_file(directory / 'model.glb'),
        'photo_sha256': hash_file(directory / 'photo.jpg'),
        'views': {name: hash_file(directory / 'orthographic' / f'{name}.png') for name in FACES},
    }
    if any(inputs.get(key) != value for key, value in expected.items()):
        raise ValueError('사진·GLB·정투영 자료가 검토 초안과 일치하지 않습니다.')


def coordinate_guide(image):
    marked = image.convert('RGBA')
    layer = Image.new('RGBA', marked.size)
    draw = ImageDraw.Draw(layer)
    width, height = marked.size
    for value in range(100, 1000, 100):
        x = round(value * (width - 1) / 1000)
        y = round(value * (height - 1) / 1000)
        draw.line((x, 0, x, height - 1), fill=(205, 224, 242, 84))
        draw.line((0, y, width - 1, y), fill=(205, 224, 242, 84))
        draw.text((x + 2, 3), f'x{value}', fill='white', stroke_width=1, stroke_fill='#182634')
        draw.text((3, y + 2), f'y{value}', fill='white', stroke_width=1, stroke_fill='#182634')
    return Image.alpha_composite(marked, layer)


def photo_features(directory, inputs):
    cache = directory / 'orthographic-photo-response.json'
    if cache.is_file():
        saved = read_json(cache)
        if saved.get('photo_sha256') != inputs['photo_sha256']:
            raise ValueError('저장된 특징 목록과 원본 사진이 일치하지 않습니다.')
        return PhotoFeatures.model_validate(saved['features'])
    prompt = (
        'List the visible building windows first. Look for glazing with a discernible outer frame, '
        'including the upper storey and the wall that recedes in perspective. Trace each whole frame; '
        'one pair of panes within the same continuous frame is one feature. '
        'An arched or pointed top needs points for the top and shoulders. '
        'Then identify clear doors, openings, walls, posts, roofs, foundations and steps. '
        'Use a singular kind from window, door, opening, wall, post, roof, foundation, step. '
        'Use shape rectangle, arched, triangular, irregular, or null. '
        'Use a lowercase facade ID for each distinct wall plane, shared by the windows on it. '
        'The first image is the original; the second is the same photo with coordinate guides. '
        'Write ordered [x,y] points using the visible grid from 0 to 1000. The x label is horizontal '
        'and the y label is vertical. Begin at the actual frame corner in the photo, and check that the '
        'center of the submitted polygon lies on the window. Leave facade null when uncertain. '
        'Exclude roof edging, seams, neighboring buildings, and vegetation.'
    )
    with Image.open(directory / 'photo.jpg') as photo:
        parts = [{'text': prompt}, image_part(photo), image_part(coordinate_guide(photo))]
    response = request_review_stage(parts, PhotoFeatures, '원본 사진 특징')
    with TemporaryDirectory(prefix='.ortho-photo-', dir=directory) as temporary:
        provider = directory / 'orthographic-photo-provider.json'
        raw = Path(temporary) / provider.name
        write_json(raw, response)
        raw.replace(provider)
        try:
            features = read_plan(response, PhotoFeatures)
        except ValueError as error:
            raise ValueError(f'Gemini 사진 특징 응답을 검증하지 못했습니다. {provider.name}을 확인해 주세요.') from error
        staged = Path(temporary) / cache.name
        write_json(staged, {'photo_sha256': inputs['photo_sha256'], 'features': features.model_dump(mode='json')})
        staged.replace(cache)
    return features


def request_matches(directory, overlay, features, candidates):
    need = sorted({feature.facade for feature in features.features
                   if feature.kind in {'window', 'door', 'opening'} and feature.facade is not None})
    if not need:
        return Matches(walls=[])
    prompt = (
        'Match the listed original-photo walls to the four orthographic references. Use the eave profile '
        'and the silhouette of the whole wall before selecting a depth candidate. The photo feature '
        'IDs and shapes are fixed. Locate the physical wall, using eaves, wall corners and floor lines '
        'as landmarks. The direction names label the grid images; they do not name the front of the building. '
        'Do not search for a matching window shape in the mesh; it may be absent or misplaced. '
        'For each wall return the direction, wall depth (grid index from candidates), and three or four '
        'paired landmarks enclosing the photographed features on that wall. Use the same physical '
        'corners in both images, ordered around the wall, with full-image [x,y] normalized from 0 to 1000, '
        'origin top left. Prefer four points, with three allowed on a triangular wall. '
        'When possible supply an independent fifth landmark on the same wall in photo_check and view_check. '
        'The x labels are horizontal and the y labels vertical. Omit walls that cannot be matched, '
        'even if they contain multiple photographed features. Walls: '
        + ', '.join(need) + '. '
        + 'Photo features: ' + json.dumps(features.model_dump(mode='json'), separators=(',', ':'))
    )
    parts = [{'text': prompt}, image_part(coordinate_guide(overlay))]
    for name in FACADES:
        parts.append({'text': f'{name}: wall depth candidates ' + json.dumps(candidates[name])})
        with Image.open(directory / 'orthographic' / f'{name}.png') as view:
            parts.append(image_part(coordinate_guide(view)))
    return read_plan(request_review_stage(parts, Matches, '정투영 외벽 대응'), Matches)


def correspond(match):
    source, target = (valid_outline(points) for points in (match.photo_points, match.view_points))
    if len(source) == 4:
        return source, wall_projection(source, target)
    basis = np.column_stack((source, np.ones(len(source))))
    if np.linalg.cond(basis) > 1e4 or abs(np.linalg.det(np.column_stack((target, np.ones(3))))) < 1e-4:
        raise ValueError('degenerate_wall_landmarks')
    return source, np.vstack((np.linalg.solve(basis, target).T, [0, 0, 1]))


def checked_correspondence(match, size):
    source, transform = correspond(match)
    face = FACES[match.direction]
    if match.photo_check is not None:
        check = np.asarray(match.photo_check)[None, :] / 1000
        expected = np.asarray(match.view_check) / 1000
        error = (project_outline(check, transform)[0] - expected) * size[[face.across, face.up]]
        if np.linalg.norm(error) > 1.75:
            raise ValueError('check_landmark_disagrees')
    return source, transform


def projected_feature(feature, match, size):
    source, transform = checked_correspondence(match, size)
    outline = valid_outline(feature.photo_outline_xy)
    if not within(outline, source, tolerance=.035):
        raise ValueError('outside_photo_wall')
    mapped = project_outline(outline, transform)
    return checked_feature_shape(feature, mapped)


def checked_feature_shape(feature, mapped):
    if np.any((mapped < -.025) | (mapped > 1.025)):
        raise ValueError('outside_reference_view')
    if feature.kind == 'window' and feature.shape == 'rectangle' and len(mapped) == 4:
        x, y = np.sort(mapped, axis=0).T
        left, right = x[:2].mean(), x[2:].mean()
        top, bottom = y[:2].mean(), y[2:].mean()
        mapped = np.array([[left, top], [right, top], [right, bottom], [left, bottom]])
    return np.clip(mapped, 0, 1)


def outline_pixel_mask(mapped, shape):
    height, width = shape
    size = (width * CELL_PIXELS, height * CELL_PIXELS)
    image = Image.new('1', size)
    points = np.rint(mapped * (np.array(size) - 1)).astype(int)
    ImageDraw.Draw(image).polygon([tuple(point) for point in points], fill=1)
    return np.asarray(image)


def cell_mask(mapped, shape):
    height, width = shape
    samples = outline_pixel_mask(mapped, shape).reshape(height, CELL_PIXELS, width, CELL_PIXELS)
    return samples.mean(axis=(1, 3)) >= .28


def wall_patch_candidates(match, walls):
    polygon = valid_outline(match.view_points)
    eligible = [wall for wall in walls if wall.direction == match.direction and abs(wall.depth - match.depth) <= 1]
    if not eligible:
        return []
    anchor = cell_mask(polygon, eligible[0].mask.shape)
    count = int(anchor.sum())
    if not count:
        return []
    candidates = []
    for wall in eligible:
        overlap = int(np.count_nonzero(wall.mask & anchor))
        if overlap >= .15 * int(wall.mask.sum()):
            candidates.append((overlap / count, wall))
    return sorted(candidates, key=lambda candidate: (-candidate[0], candidate[1].number))


def photo_wall_mask(wall, source, transform, photo_size):
    width, height = photo_size
    rows, cols = wall.mask.shape
    if min(photo_size) < 2:
        raise ValueError('wall_projection_outside_photo')
    to_grid = np.diag([cols, rows, 1]) @ transform @ np.diag([1 / (width - 1), 1 / (height - 1), 1])
    if abs(to_grid[2, 2]) < 1e-9:
        raise ValueError('wall_projection_outside_photo')
    coefficients = (to_grid / to_grid[2, 2]).ravel()[:8]
    projected = Image.fromarray(wall.mask).convert('L').transform(
        photo_size, Image.Transform.PERSPECTIVE, coefficients, Image.Resampling.NEAREST)
    # Discard the projection across the vanishing line from the landmarks.
    x, y = source.mean(axis=0) * [width - 1, height - 1]
    sign = np.sign(coefficients[6] * x + coefficients[7] * y + 1)
    ys, xs = np.ogrid[:height, :width]
    visible = (coefficients[6] * xs + coefficients[7] * ys + 1) * sign > 0
    return Image.fromarray(np.where(visible, np.asarray(projected), 0).astype(np.uint8))


def write_wall_map(directory, occupied, depths, walls):
    records = save_wall_maps(directory / 'wall-map', occupied, depths, walls)
    write_json(directory / 'wall-map.json', {'size_xyz': list(occupied.shape), 'walls': records,
                                            'shared_edge_candidates': shared_edge_candidates(walls)})


def write_photo_wall_overlay(directory, photo, walls, matches, original, origin):
    with Image.open(photo) as source:
        image = source.convert('RGB')
    records, tags = [], []
    for match in matches.walls:
        record = {'facade': match.facade, 'direction': match.direction, 'depth': match.depth}
        records.append(record)
        try:
            visible = FACES[match.direction].visible_levels(original)
            if not np.any(visible == match.depth):
                raise ValueError('wall_hidden_in_reference')
            source, transform = checked_correspondence(match, np.array(original.shape))
            candidates = wall_patch_candidates(match, walls)
            record['candidates'] = [{'wall': wall.label, 'anchor_coverage': round(coverage, 3)}
                                    for coverage, wall in candidates]
            if not candidates or candidates[0][0] < .20:
                raise ValueError('insufficient_wall_overlap')
            coverage, wall = candidates[0]
            if len(candidates) > 1 and coverage - candidates[1][0] < .08:
                raise ValueError('ambiguous_wall_overlap')
            mask = photo_wall_mask(wall, source, transform, image.size)
            if not mask.getbbox():
                raise ValueError('wall_projection_outside_photo')
        except ValueError as error:
            record.update(status='held', reason=str(error))
            continue
        tint_mask(image, mask, wall.color, opacity=65)
        tags.append((label_point(np.asarray(mask) > 0), wall.label, wall.color, source))
        record.update(status='linked', wall=wall.label, photo_landmarks_xy=match.photo_points)
    draw = ImageDraw.Draw(image)
    for point, label, color, source in tags:
        for x, y in np.rint(source * (np.asarray(image.size) - 1)).astype(int):
            draw.ellipse((x - 3, y - 3, x + 3, y + 3), fill='#fdf7ee', outline='#182430')
        wall_tag(image, point, label, color)
    image.save(directory / 'photo-walls.png')
    write_json(directory / 'photo-walls.json', {'correspondence_source': origin, 'facades': records})


def paint_features(original, materials, labelled, matches):
    colors = materials.copy()
    walls = {wall.facade: wall for wall in matches.walls}
    records, masks = {}, {}
    size = np.asarray(original.shape)
    visible_by_direction = {direction: FACES[direction].visible_levels(original)
                            for direction in {match.direction for match in matches.walls}}
    support_by_wall = {}
    for label, feature in labelled.items():
        record = {'id': label, 'kind': feature.kind, 'facade': feature.facade,
                  'photo_outline_xy': feature.photo_outline_xy}
        records[label] = record
        if feature.kind not in {'window', 'door', 'opening'}:
            record.update(status='identified', reason='recorded_photo_feature')
            continue
        match = walls.get(feature.facade)
        if match is None:
            record.update(status='held', reason='wall_not_matched')
            continue
        face = FACES[match.direction]
        record.update(direction=match.direction, depth=match.depth)
        try:
            if match.depth >= original.shape[face.axis]:
                raise ValueError('wall_outside_grid')
            if not np.any(visible_by_direction[match.direction] == match.depth):
                raise ValueError('wall_hidden_in_reference')
            mapped = projected_feature(feature, match, size)
            record['view_outline_xy'] = np.rint(mapped * 1000).astype(int).tolist()
            key = match.direction, match.depth
            if key not in support_by_wall:
                support_by_wall[key] = face.layer_support(original, match.depth)
            support = support_by_wall[key]
            mask = cell_mask(mapped, support.shape)
            covered = mask & (support >= 0)
            coverage = int(covered.sum()) / max(int(mask.sum()), 1)
            record['wall_coverage'] = round(coverage, 3)
            if coverage < .60:
                raise ValueError('insufficient_wall_support')
            rows, cols = np.nonzero(covered)
            cells = face.cells(rows, cols, support[rows, cols], original.shape)
            masks[label] = set(map(tuple, cells))
        except ValueError as exc:
            record.update(status='held', reason=str(exc))

    protected = set().union(*(cells for label, cells in masks.items() if labelled[label].kind != 'window'))
    usage = Counter(cell for label, cells in masks.items() if labelled[label].kind == 'window' for cell in cells)
    for label, cells in masks.items():
        record = records[label]
        if labelled[label].kind != 'window':
            record.update(status='protected', reason='photo_opening', blocks=len(cells))
        elif any(cell in protected or usage[cell] > 1 for cell in cells):
            record.update(status='held', reason='overlapping_feature')
        else:
            coordinates = list(sorted(cells))
            colors[tuple(np.array(coordinates).T)] = 'glass'
            record.update(status='applied', glass_blocks=len(cells), cells=[list(map(int, cell)) for cell in coordinates])
    return colors, list(records.values())


def outline_view(image, polygon, label, color):
    width, height = image.size
    points = [(round(x * (width - 1) / 1000), round(y * (height - 1) / 1000)) for x, y in polygon]
    draw = ImageDraw.Draw(image)
    draw.line(points + points[:1], fill=color, width=3)
    x, y = min(points, key=lambda point: point[1])
    draw.text((x, max(0, y - 14)), label, fill=color, stroke_width=2, stroke_fill='#14212c')


def finish_orthographic(directory, *, response_path=None):
    job = read_json(directory / 'review.json')
    if job.get('format') != JOB_FORMAT:
        raise ValueError('6방향 자동 보정용 검토 초안을 지정해 주세요.')
    out = directory / 'result'
    if out.exists():
        raise ValueError('이 초안의 결과가 이미 있습니다.')
    inputs = job['inputs']
    check_inputs(directory, inputs)
    saved_response = response_path or directory / 'orthographic-response.json'
    if saved_response.is_file() or response_path is not None:
        bundle = read_json(saved_response)
        if bundle.get('format') != RESPONSE_FORMAT or bundle.get('inputs') != inputs:
            raise ValueError('저장된 응답과 사진·GLB·정투영 자료가 일치하지 않습니다.')
        features = PhotoFeatures.model_validate(bundle['features'])
        matches = Matches.model_validate(bundle['matches'])
        origin = 'replay'
    else:
        features = photo_features(directory, inputs)
        origin = 'api'
    labelled = {f'F{i}': feature for i, feature in enumerate(features.features, 1)}
    overlay = numbered_source(directory / 'photo.jpg', labelled)
    if origin == 'api':
        overlay.save(directory / 'photo-features.jpg', quality=94)
        matches = request_matches(directory, overlay, features, job['wall_candidates'])
    bundle = {'format': RESPONSE_FORMAT, 'inputs': inputs, 'features': features.model_dump(mode='json'),
              'matches': matches.model_dump(mode='json')}
    mesh = directory / 'model.glb'
    _, _, grid, original, depths, _ = load_grid(mesh, inputs['extent'], inputs['front_yaw'])
    walls = detect_walls(original, depths)
    texture = draft_materials(mesh, grid)
    materials = texture if texture is not None else np.full(original.shape, 'white_concrete', dtype='<U19')
    colors, records = paint_features(original, materials, labelled, matches)
    before, after = build_from_grid(original, materials), build_from_grid(original, colors)

    with TemporaryDirectory(prefix='.ortho-result-', dir=directory) as temporary:
        stage = Path(temporary) / 'result'
        stage.mkdir()
        copy2(directory / 'photo.jpg', stage / 'photo.jpg')
        overlay.save(stage / 'photo-features.jpg', quality=94)
        write_wall_map(stage, original, depths, walls)
        write_photo_wall_overlay(stage, directory / 'photo.jpg', walls, matches, original, origin)
        copytree(directory / 'orthographic', stage / 'orthographic')
        for name, face in FACES.items():
            with Image.open(stage / 'orthographic' / f'{name}.png') as incoming:
                reference = incoming.convert('RGB')
            block_image = blocks_image(original, colors, face)
            for record in records:
                if record.get('direction') != name or 'view_outline_xy' not in record:
                    continue
                color = '#8fead3' if record['status'] == 'applied' else '#f3b56c'
                outline_view(reference, record['view_outline_xy'], record['id'], color)
                outline_view(block_image, record['view_outline_xy'], record['id'], color)
            reference.save(stage / 'orthographic' / f'{name}-matches.png')
            block_image.save(stage / 'orthographic' / f'{name}-blocks.png')
        write_json(stage / 'orthographic-response.json', bundle)
        write_json(stage / 'blocks-before.json', before.as_dict())
        write_json(stage / 'blocks.json', after.as_dict())
        write_json(stage / 'mesh-review.json', {
            'format': REVIEW_FORMAT, 'extent': inputs['extent'], 'mesh_sha256': inputs['mesh_sha256'],
            'photo': 'photo.jpg', 'front_yaw': inputs['front_yaw'], 'size': grid.size.tolist(),
            'before_count': len(before.blocks), 'after_count': len(after.blocks), 'texture_sampled': texture is not None,
            'views': [], 'orthographic_views': list(FACES), 'features': records, 'feature_source': origin,
            'correction': {'added': 0, 'removed': 0},
            'windows': {'applied': [item for item in records if item['status'] == 'applied'],
                        'skipped': [item for item in records if item['kind'] == 'window' and item['status'] == 'held']},
        })
        stage.rename(out)
    if origin == 'api' and not saved_response.exists():
        copy2(out / 'orthographic-response.json', saved_response)
    windows = sum(record['status'] == 'applied' for record in records)
    print(f'사진 특징 {len(records)}개 · 창문 {windows}개 적용 - {out}')
