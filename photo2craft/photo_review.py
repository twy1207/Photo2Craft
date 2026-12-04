"""Detect windows in the color photo and match the same IDs to Clay."""
from base64 import b64encode
from hashlib import sha256
from io import BytesIO
from itertools import combinations
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated
from urllib.error import HTTPError

import numpy as np
from PIL import Image, ImageDraw
from pydantic import Field, StrictInt, ValidationError, field_validator

from .analyze import api_schema, generate_content, read_plan
from .clay import RESOLUTION, raster_mask
from .compile import COLORS
from .gemini_auth import load_review_key
from .model import Material, Model
from .surface_review import GEMINI_MODEL, write_json
from .windows import Point, Quad, wall_panel


WindowPolygon = Annotated[list[Point], Field(min_length=3, max_length=16)]


class SourceWindow(Model):
    photo_outline_xy: WindowPolygon
    trim_color: str | None


class SourceReview(Model):
    wall_material: Material
    base_material: Material
    roof_material: Material
    windows: list[SourceWindow]

    @field_validator('windows', mode='before')
    @classmethod
    def keep_valid_windows(cls, value, info):
        return review_entries(value, SourceWindow, 'photo', info.context)


class ClayWindow(Model):
    id: str
    wall: StrictInt | None
    view: StrictInt | None
    clay_outline_xy: WindowPolygon | None


class ClayWall(Model):
    wall: StrictInt
    photo_corners_xy: Quad | None


class PhotoWallLandmarks(ClayWall):
    material: Material


class ClayReview(Model):
    walls: list[ClayWall]
    windows: list[ClayWindow]

    @field_validator('windows', mode='before')
    @classmethod
    def keep_valid_windows(cls, value, info):
        return review_entries(value, ClayWindow, 'clay', info.context)


def review_entries(value, model, stage, context):
    if not isinstance(value, list) or context is None:
        return value
    valid = []
    for index, item in enumerate(value, 1):
        try:
            valid.append(model.model_validate(item))
        except ValidationError:
            context.append({'name': f'entry {index}', 'stage': stage, 'reason': 'invalid_window_proposal'})
    return valid


def image_part(image):
    buffer = BytesIO()
    image.convert('RGB').save(buffer, format='JPEG', quality=94)
    return {'inlineData': {'mimeType': 'image/jpeg', 'data': b64encode(buffer.getvalue()).decode('ascii')}}


def numbered_source(photo, windows):
    with Image.open(photo) as source:
        image = source.convert('RGB')
    draw = ImageDraw.Draw(image)
    color = '#ff48bd'
    for label, window in windows.items():
        points = [(round(x * (image.width - 1) / 1000), round(y * (image.height - 1) / 1000))
                  for x, y in window.photo_outline_xy]
        draw.polygon(points, outline=color, width=2)
        x, y = min(points, key=lambda point: point[1])
        draw.text((x, max(0, y - 14)), label, fill=color, stroke_width=2, stroke_fill='#131313')
    return image


def request_review_stage(parts, schema, stage, *, max_output_tokens=4096):
    key = load_review_key()
    if not key:
        raise ValueError('gemini-auth로 무료 프로젝트의 API 키를 등록해 주세요. 검토 초안은 저장되어 있습니다.')
    payload = {'contents': [{'role': 'user', 'parts': parts}], 'generationConfig': {
        'responseMimeType': 'application/json', 'responseSchema': api_schema(schema),
        'temperature': .1, 'maxOutputTokens': max_output_tokens}}
    try:
        return generate_content(payload, GEMINI_MODEL, key)
    except HTTPError as exc:
        raise ValueError(f'Gemini {stage} 검토 HTTP {exc.code}. 완료된 응답은 저장되어 있습니다.') from None
    except OSError:
        raise ValueError(f'Gemini {stage} 검토에 연결할 수 없습니다. 완료된 응답은 저장되어 있습니다.') from None


def request_source(photo):
    prompt = (
        'Inspect this exterior photo. Scan every visible facade from top to bottom and left to right. '
        'Return every visible window with a recognizable outer frame, including small upper and side windows. '
        'Give one polygon for each distinct frame. Two frames separated by masonry are separate windows. '
        'Include all panes inside one outer frame from left jamb to right jamb and from sill to lintel or arch tip. '
        'Trace the curve or peak of arched windows and the diagonal edge of triangular windows. Use a polygon in '
        'perimeter order, and keep the full width. Do not count mullions, reflections, curtains or furniture as '
        'separate features. Exclude doors, louvers, clocks, roof trim and neighboring buildings. For each window '
        'use photo_outline_xy with 3 to 16 points [x,y], integers from 0 to 1000 normalized to the full photo. '
        '[0,0] is the upper left and y increases down. Do not use a window crop or an imaginary straight-on view '
        'as the coordinate system. Set trim_color to the visible outer frame color as #RRGGBB, or null if unclear. '
        'Give the main photo-derived wall, roof and base finishes as block names. Use the same finish across '
        'sun and shade. The palette is ' + ', '.join(name for name in COLORS if name != 'glass') + '.'
    )
    return request_review_stage([{'text': prompt}, {
        'inlineData': {'mimeType': 'image/jpeg', 'data': b64encode(photo.read_bytes()).decode('ascii')},
    }], SourceReview, '원본 사진')


def request_clay(directory, views, walls, windows):
    prompt = (
        'The first image has the fixed F window labels. Keep every label and preserve facade, row, and '
        'left-to-right order. Match the walls first. Return each known W ID and its view for the corresponding F '
        'label. Give photo_corners_xy for the same four physical wall points in the full first image, in order '
        'Wn.1 through Wn.4. If a landmark is uncertain, set photo_corners_xy to null. '
        'When four corresponding points are clear, local projection can transfer each photo outline. Set '
        'clay_outline_xy to null if the window cannot be traced independently. If the wall landmarks are unclear '
        'but the window is identifiable in plain Clay, give the entire outer Clay outline as a fallback, 3 to 16 '
        'points. Use [x,y] in 0..1000 from the top left of the full indicated image for all coordinates. '
        'Use the annotated views only to identify wall IDs and landmarks. If no wall or Clay outline can be '
        'matched, keep the F label and set wall, view and clay_outline_xy to null. '
        'Window IDs to match are ' + ', '.join(windows) + '.'
    )
    parts = [{'text': prompt}, image_part(numbered_source(directory / 'photo.jpg', windows))]
    for view in views:
        shown = [(number, wall) for number, wall in walls.items() if wall.view == view]
        with Image.open(directory / 'clay' / f'view-{view:02d}.jpg') as clay:
            parts.extend(({'text': f'Plain Clay view {view} for clay_outline_xy.'}, image_part(clay)))
            if shown:
                parts.extend(({'text': f'Clay view {view} with wall labels.'},
                              image_part(wall_panel(clay, shown, annotated_only=True))))
    return request_review_stage(parts, ClayReview, 'Clay 대응')


def source_windows(review):
    return {f'F{index}': window for index, window in enumerate(review.windows, 1)}


def compound_window_ids(windows):
    outlines = {window.id: np.asarray(window.photo_outline_xy) for window in windows}
    masks = {label: raster_mask([outline * (RESOLUTION - 1) / 1000]) for label, outline in outlines.items()}
    areas = {label: int(mask.sum()) for label, mask in masks.items()}
    boxes = {label: (outline.min(axis=0), outline.max(axis=0)) for label, outline in outlines.items()}
    compounds = set()
    for label, mask in masks.items():
        children = [other for other in masks if 0 < areas[other] < .55 * areas[label]
                    and (mask & masks[other]).sum() >= .9 * areas[other]]
        for left, right in combinations(children, 2):
            lo_l, hi_l = boxes[left]
            lo_r, hi_r = boxes[right]
            gap = max(lo_l[0], lo_r[0]) - min(hi_l[0], hi_r[0])
            vertical_overlap = min(hi_l[1], hi_r[1]) - max(lo_l[1], lo_r[1])
            width, height = np.minimum(hi_l - lo_l, hi_r - lo_r)
            if (gap >= .35 * width and vertical_overlap >= .65 * height
                    and areas[left] + areas[right] >= .15 * areas[label]):
                compounds.add(label)
                break
    return compounds


def consistent_window_centers(photo, clay):
    """Find agreement across a wall before trusting a disputed correspondence."""
    if len(photo) < 5:
        return np.zeros(len(photo), dtype=bool)
    basis = np.column_stack((photo, np.ones(len(photo))))
    minimum = max(5, int(np.ceil(.65 * len(photo))))
    tolerance = 4.5 / RESOLUTION
    best = None
    for indices in combinations(range(len(photo)), 3):
        rows = basis[list(indices)]
        if abs(np.linalg.det(rows)) < .002:
            continue
        affine = np.linalg.solve(rows, clay[list(indices)])
        scales = np.linalg.svd(affine[:2], compute_uv=False)
        if np.linalg.det(affine[:2]) <= 0 or scales.min() < .15 or scales.max() > 4:
            continue
        errors = np.linalg.norm(basis @ affine - clay, axis=1)
        inliers = errors <= tolerance
        if inliers.sum() < minimum or (np.ptp(photo[inliers], axis=0) < .07).any():
            continue
        score = (int(inliers.sum()), -float(errors[inliers].sum()))
        if best is None or score > best[0]:
            best = score, inliers
    if best is None:
        return np.zeros(len(photo), dtype=bool)
    inliers = best[1]
    affine = np.linalg.lstsq(basis[inliers], clay[inliers], rcond=None)[0]
    return inliers & (np.linalg.norm(basis @ affine - clay, axis=1) <= tolerance)


def review_inputs(directory, views, mesh_hash):
    return {'views': views, 'mesh_sha256': mesh_hash,
            'photo_sha256': sha256((directory / 'photo.jpg').read_bytes()).hexdigest(),
            'clay_sha256': {str(view): sha256((directory / 'clay' / f'view-{view:02d}.jpg').read_bytes()).hexdigest()
                            for view in views}}


def request_projected_review(directory, views, walls, mesh_hash):
    photo = directory / 'photo.jpg'
    inputs = review_inputs(directory, views, mesh_hash)
    pending = directory / 'photo-clay-source-response.json'
    if pending.is_file():
        saved = json.loads(pending.read_text(encoding='utf-8-sig'))
        if not isinstance(saved, dict) or saved.get('photo_sha256') != inputs['photo_sha256']:
            raise ValueError('원본 사진이 변경되었습니다. 새 검토 초안을 준비해 주세요.')
        photo_response = saved['response']
    else:
        photo_response = request_source(photo)
        with TemporaryDirectory(prefix='.photo-clay-source-', dir=directory) as work:
            stage = Path(work) / pending.name
            write_json(stage, {'photo_sha256': inputs['photo_sha256'], 'response': photo_response})
            stage.replace(pending)
    review = read_plan(photo_response, SourceReview, context=[])
    windows = source_windows(review)
    clay_response = request_clay(directory, views, walls, windows) if windows else None
    return {**inputs, 'photo_response': photo_response, 'clay_response': clay_response}


def merge_projected_review(bundle, inputs, walls, skipped):
    if any(bundle.get(name) != value for name, value in inputs.items()):
        raise ValueError('저장된 창 검토 응답과 사진·GLB·Clay 시점이 일치하지 않습니다.')
    source = read_plan(bundle['photo_response'], SourceReview, context=skipped)
    original = source_windows(source)
    clay = (read_plan(bundle['clay_response'], ClayReview, context=skipped)
            if bundle['clay_response'] is not None else ClayReview(walls=[], windows=[]))
    landmarks = {wall.wall: wall.model_dump() | {'material': source.wall_material}
                 for wall in clay.walls if wall.wall in walls}
    matches = {}
    for window in clay.windows:
        if window.id not in original or window.id in matches:
            skipped.append({'name': window.id, 'stage': 'clay', 'reason': 'unknown_or_duplicate_window'})
            continue
        if window.view not in inputs['views']:
            continue
        if window.clay_outline_xy is None and not (
            window.wall in landmarks and walls[window.wall].view == window.view
            and landmarks[window.wall]['photo_corners_xy'] is not None
        ):
            continue
        matches[window.id] = window
    features = []
    for label, window in original.items():
        match = matches.get(label)
        clay_fields = match.model_dump(exclude={'id'}) if match is not None else {
            'wall': None, 'view': None, 'clay_outline_xy': None}
        if clay_fields['wall'] not in walls or walls[clay_fields['wall']].view != clay_fields['view']:
            clay_fields['wall'] = None
        features.append({'id': label, **window.model_dump(), **clay_fields})
    layout = source.model_dump(exclude={'windows'}) | {
        'features': features, 'walls': list(landmarks.values()), 'roofs': []}
    return layout, {'photo_windows': len(original),
                    'clay_matches': sum(window.clay_outline_xy is not None for window in matches.values()),
                    'landmark_matches': sum(window.clay_outline_xy is None for window in matches.values())}
