"""Loopback viewer for examples and locally converted buildings."""
from email import policy
from functools import lru_cache
from hashlib import sha256
from email.parser import BytesParser
import json
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from urllib.parse import unquote, urlsplit
from uuid import uuid4

from .edit_materials import EDIT_COLORS, VIEWER_BRIGHTNESS, VIEWER_COLORS
from .java_export import MAX_STRUCTURE_SIDE, datapack_zip, structure_nbt


PHOTO_TYPES = {'.jpg': 'image/jpeg', '.png': 'image/png', '.webp': 'image/webp'}


class ExampleCatalog:
    def __init__(self, examples: Path):
        self.entries, self.buildings, self.assets, self.sources = {}, {}, {}, {}
        self.window_references = {}
        self.detail_references = {}
        self.wall_references = {}
        self.color_reviews = {}
        root = examples.resolve()
        project = root.parent
        local = project / '.local'
        inputs = local / 'archive/inputs'
        outputs = project / 'outputs'
        bundled = root / 'gothic-mesh'

        def example_reference(building, name):
            path = root / building / name
            return path if path.is_file() else root / f'{building}-{name}'

        gothic_credit = self.credit(bundled / 'source.json')
        schroder_credit = self.credit(root / 'schroder/source.json')
        current = outputs / 'current'
        schroder = local / 'cases/schroder'
        house = inputs / 'house-render'
        house_reference = outputs / 'references/house-render/house-render-glb-window-comparison'
        house_result = current / 'house-render/house-render-unified-material-comparison-48-reviewed'
        school_result = current / 'ash-street/ash-street-unified-material-comparison-64-reviewed'
        self.add_source('gothic-mesh', '고딕 주택', 512, 48, bundled / 'model.glb', bundled / 'photo.jpg',
                        results=(bundled,), credit=gothic_credit,
                        window_reference=bundled / 'window-reference.json',
                        detail_reference=bundled / 'detail-reference.json')
        self.add_source('schroder', '리트벨트 슈뢰더 주택', 1024, 64, schroder / 'review/model.glb',
                        schroder / 'review/schroder-crop.jpg',
                        results=(schroder / 'foundation',), credit=schroder_credit)
        self.add_source('house-render', '신규 주택 렌더', 512, 48, house / 'model.glb', house / 'photo.png',
                        results=(house_result, house_reference),
                        window_reference=house_reference / 'mesh-review.json',
                        detail_reference=example_reference('house-render', 'detail-reference.json'))
        self.add_source('ash-street', 'Ash Street School', 512, 64, inputs / 'ash-street/generation/model.glb',
                        inputs / 'ash-street/input.jpg',
                        results=(school_result,),
                        window_reference=example_reference('ash-street', 'window-reference.json'),
                        detail_reference=example_reference('ash-street', 'detail-reference.json'),
                        wall_reference=example_reference('ash-street', 'wall-reference.json'))

    @staticmethod
    def credit(path):
        if path.is_file():
            return json.loads(path.read_text(encoding='utf-8'))
        return None

    def add_source(self, key, title, resolution, extent, mesh, photo, *, yaw=0, results=(), credit=None,
                   window_reference=None, detail_reference=None, wall_reference=None):
        if not mesh.is_file():
            return
        photo = photo if photo.is_file() else None
        self.register_building(key, title, extent, resolution=resolution, yaw=yaw, mesh=mesh, photo=photo,
                               photo_type=PHOTO_TYPES.get(photo.suffix) if photo else None, credit=credit)
        digest = (sha256(mesh.read_bytes()).hexdigest() if results or detail_reference is not None
                  or wall_reference is not None else None)
        if detail_reference is not None and detail_reference.is_file():
            if json.loads(detail_reference.read_bytes()).get('mesh_sha256') == digest:
                self.detail_references[key] = detail_reference
        if wall_reference is not None and wall_reference.is_file():
            if json.loads(wall_reference.read_bytes()).get('mesh_sha256') == digest:
                self.wall_references[key] = wall_reference
        if window_reference is not None and window_reference.is_file():
            self.window_references[key] = window_reference
        for directory in results:
            try:
                if self.add_mesh_result(directory, building=key, mesh_digest=digest):
                    self.window_references.setdefault(key, directory / 'mesh-review.json')
                    break
            except (OSError, ValueError):
                continue

    def register_building(self, key, title, extent, *, resolution=None, yaw=0, mesh=None, photo=None,
                          photo_type=None, credit=None, first=False):
        photo_url = f'/api/inputs/{key}/photo' if photo is not None and photo_type else None
        model_url = f'/api/inputs/{key}/model.glb' if mesh is not None else None
        if photo_url:
            self.assets[photo_url] = (photo, photo_type)
        if model_url:
            self.assets[model_url] = (mesh, 'model/gltf-binary')
            self.sources[key] = (photo, mesh)
        building = {'id': key, 'title': title, 'resolution': resolution, 'extent': extent, 'front_yaw': yaw,
                    'photo': photo_url, 'model': model_url, 'credit': credit}
        self.buildings = {key: building, **self.buildings} if first else {**self.buildings, key: building}

    def listing(self):
        buildings = list(self.buildings.values())
        return {'buildings': buildings, 'examples': [
            {k: entry[k] for k in ('id', 'building', 'title', 'variant', 'extent', 'kind', 'version')}
            for entry in self.entries.values() if entry['kind'] != 'resized' and entry['building'] in self.buildings
        ]}

    def add_mesh_result(self, directory: Path, *, building='mesh', title='로컬 GLB 변환 결과',
                        result_id=None, kind='saved', mesh_digest=None, first=False):
        report = json.loads((directory / 'mesh-review.json').read_bytes())
        if not isinstance(report, dict) or report.get('format') != 'photo2craft-mesh-review-v1':
            raise ValueError('지원되는 GLB 변환 결과를 지정해 주세요.')
        if mesh_digest is not None and report.get('mesh_sha256') != mesh_digest:
            return False
        size = report.get('size')
        if (not isinstance(size, list) or len(size) != 3
                or not all(type(v) is int and 1 <= v <= MAX_STRUCTURE_SIDE for v in size)):
            raise ValueError('블록 격자 크기를 확인할 수 없습니다.')
        extent = report.get('extent', max(size))
        if type(extent) is not int or not 16 <= extent <= MAX_STRUCTURE_SIDE:
            raise ValueError('변환 결과의 최장변을 확인할 수 없습니다.')
        result_id = result_id or building
        existing = self.buildings.get(building)
        variants = [('after', 'blocks.json', '변환 결과')]
        if kind == 'resized':
            variants = [('after', 'blocks.json', '보정 후')]
        elif (directory / 'blocks-before.json').is_file():
            variants = [('after', 'blocks.json', '보정 후'), ('before', 'blocks-before.json', '보정 전')]
        elif (directory / 'blocks-foundation.json').is_file():
            variants = [('after', 'blocks-foundation.json', '보정 후'), ('before', 'blocks.json', '보정 전')]
        entries = {}
        for version, filename, variant in variants:
            scene = json.loads((directory / filename).read_bytes())
            if not isinstance(scene, dict) or scene.get('format') != 'photo2craft-blocks-v1' or not scene.get('blocks'):
                raise ValueError('블록 데이터 형식을 확인할 수 없습니다.')
            notes = ['GLB 텍스처를 Minecraft 재질로 변환했습니다.' if report.get('texture_sampled')
                     else 'GLB 표면을 흰색 콘크리트 블록으로 변환했습니다.']
            if version == 'after':
                notes.extend(result_notes(report))
            key = f'{result_id}-{version}'
            color_cleanup = (version == 'after' and bool(report.get('texture_sampled'))
                             and (building in self.sources or kind == 'converted'))
            if color_cleanup:
                self.color_reviews[key] = report
            entries[key] = {
                'id': key, 'building': building, 'title': existing['title'] if existing else title,
                'kind': kind, 'version': version, 'variant': variant, 'view': 'front_right',
                'size': size, 'extent': extent, 'notes': notes, 'scene': scene,
                'colors': VIEWER_COLORS, 'brightness': VIEWER_BRIGHTNESS, 'editable': True,
                'color_cleanup': color_cleanup,
                'resize_range': [16, MAX_STRUCTURE_SIDE] if building in self.sources or kind == 'converted' else None,
            }
        if kind == 'converted' and len(entries) == 2:
            after, before = entries.values()
            if after['scene'] == before['scene']:
                after['variant'] = '변환 결과'
                del entries[before['id']]
        if existing is None and kind == 'saved':
            name = report.get('photo')
            photo_type = {'photo' + ext: mime for ext, mime in PHOTO_TYPES.items()}.get(name)
            photo = directory / name if photo_type else None
            self.register_building(building, title, extent, photo=photo if photo and photo.is_file() else None,
                                   photo_type=photo_type, first=first)
        self.entries = {**self.entries, **entries}
        return True

    @lru_cache(maxsize=4)
    def color_suggestions(self, example):
        from .spot_cleanup import suggest_color_cleanup

        report = self.color_reviews.get(example)
        if report is None:
            raise ValueError('GLB 텍스처가 연결된 보정 결과를 선택해 주세요.')
        entry = self.entries[example]
        model = self.sources[entry['building']][1]
        content = model.read_bytes() if isinstance(model, Path) else model
        if sha256(content).hexdigest() != report.get('mesh_sha256'):
            raise ValueError('저장된 보정 결과와 입력 GLB가 일치하지 않습니다.')
        with TemporaryDirectory(prefix='photo2craft-colors-') as work:
            path = Path(work) / 'model.glb'
            path.write_bytes(content)
            return suggest_color_cleanup(path, entry, report)

    def convert(self, extent, *, building=None, files=None):
        if type(extent) is not int or extent not in (32, 48, 64):
            raise ValueError('첫 변환의 최장변은 32·48·64블록 중에서 선택해 주세요.')
        if files is None:
            if not isinstance(building, str) or building not in self.sources:
                raise ValueError('변환할 GLB를 선택해 주세요.')
            source = self.sources[building]
            title = self.buildings[building]['title']
            yaw = self.buildings[building]['front_yaw']
        else:
            source = files['photo'], files['mesh']
            building = f'upload-{uuid4().hex}'
            count = sum(key.startswith('upload-') for key in self.sources)
            title = f'내 건축물 {count + 1}'
            yaw = 0
        result_id = self.generate_result(building, extent, source, title=title, yaw=yaw, kind='converted')
        return {'building': building, 'extent': extent, 'example': result_id}

    def resize(self, entry, extent):
        limits = entry['resize_range']
        if limits is None:
            raise ValueError('입력 GLB가 연결된 결과만 크기를 다시 설정할 수 있습니다.')
        if type(extent) is not int or not limits[0] <= extent <= limits[1]:
            raise ValueError(f'최장변은 {limits[0]}~{limits[1]} 사이의 정수를 입력해 주세요.')
        building = entry['building']
        result_id = self.generate_result(building, extent, self.sources[building],
                                         title=entry['title'], yaw=self.buildings[building]['front_yaw'],
                                         kind='resized')
        return self.entries[result_id]

    def generate_result(self, building, extent, source, *, title, yaw, kind):
        from .mesh import write_review

        result_id = f'{building}-{kind}-{extent}'
        key = result_id + '-after'
        if key in self.entries:
            return key
        with TemporaryDirectory(prefix='photo2craft-convert-') as temporary:
            work = Path(temporary)
            photo, mesh = (work / 'photo' if source[0] is not None else None), work / 'model.glb'
            for data, path in zip(source, (photo, mesh)):
                if path is not None:
                    path.write_bytes(data.read_bytes() if isinstance(data, Path) else data)
            result = work / 'result'
            write_review(mesh, result, photo=photo, extent=extent, front_yaw=yaw,
                         window_reference=self.window_references.get(building),
                         detail_reference=self.detail_references.get(building),
                         wall_reference=self.wall_references.get(building))
            self.add_mesh_result(result, building=building, result_id=result_id, title=title, kind=kind)
            if building not in self.sources:
                photo_type = next(mime for ext, mime in PHOTO_TYPES.items() if (result / f'photo{ext}').is_file())
                self.register_building(building, title, extent, mesh=source[1], photo=source[0], photo_type=photo_type)
        return key


def result_notes(report):
    notes = []
    if features := report.get('automatic_features'):
        windows = sum(feature['kind'] == 'window' and feature['status'] == 'applied' for feature in features)
        doors = sum(feature['kind'] == 'door' and feature['status'] == 'applied' for feature in features)
        if windows or doors:
            notes.append(f'GLB에서 확인한 창 {windows}곳과 문 {doors}곳을 보정했습니다.')
    for detail in report.get('surface_details', []):
        if detail['status'] == 'applied':
            label = '문' if detail['kind'] == 'door' else '수풀'
            notes.append(f'GLB에서 확인한 {label}의 재질을 {len(detail["cells"])}블록에 표시했습니다.')
    if components := report.get('component_review'):
        notes.append(f'분리 조각 {components["candidates"]}개를 검토해 {len(components["removed"])}개를 정리했습니다.')
    if outline := report.get('outline'):
        applied = sum('held' not in edge for edge in outline['edges'])
        if outline['edges']:
            notes.append(f'GLB의 인접 표면에서 찾은 윤곽 {len(outline["edges"])}곳 중 {applied}곳을 정리했습니다.')
    if interior := report.get('interior'):
        notes.append(f'외관에 가려진 내부 블록 {interior["removed"]:,}개를 제거했습니다.')
    if spots := report.get('shadow_spots'):
        notes.append(f'같은 표면의 작은 명암 얼룩 {spots["recolored"]:,}칸을 주변 재질과 통일했습니다.')
    if cleanup := report.get('material_cleanup'):
        notes.append(f'같은 표면의 명암 차이를 정리해 블록 {sum(cleanup.values()):,}칸의 재질을 보정했습니다.')
    if parts := report.get('part_materials'):
        notes.append(f'같은 지붕·외벽·기둥의 재질을 {sum(parts.values()):,}칸에서 통일했습니다.')
    if (posts := report.get('posts')) and posts.get('removed'):
        notes.append(f'같은 줄의 기둥에서 격자화로 두꺼워진 몸통 {posts["removed"]:,}칸을 정리했습니다.')
    windows = report.get('windows', {})
    if inferred := windows.get('glb_inferred_count'):
        notes.append(f'GLB의 텍스처와 표면 깊이로 확인한 창 {inferred}곳을 보정했습니다.')
        if surfaced := sum(item.get('method') == 'surface' for item in windows['applied']):
            notes.append(f'창 {surfaced}곳은 외벽 모양을 유지하고 표면에 유리를 표시했습니다.')
    elif applied := windows.get('applied'):
        notes.append(f'창 {len(applied)}곳을 보정했습니다.')
    if correction := report.get('correction'):
        added, removed = correction.get('added', 0), correction.get('removed', 0)
        if added or removed:
            notes.append(f'블록 {added:,}개 추가 · {removed:,}개 제거')
    return notes


def conversion_upload(body, content_type):
    envelope = f'Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n'.encode('ascii')
    message = BytesParser(policy=policy.default).parsebytes(envelope + body)
    fields = {}
    for part in message.iter_parts():
        name = part.get_param('name', header='content-disposition')
        if part.get_content_disposition() != 'form-data' or name in fields or name not in ('photo', 'mesh', 'extent'):
            raise ValueError('사진, GLB, 크기를 한 개씩 보내 주세요.')
        fields[name] = part.get_payload(decode=True)
    if set(fields) != {'photo', 'mesh', 'extent'} or not all(fields.values()):
        raise ValueError('사진과 GLB를 모두 선택해 주세요.')
    return int(fields.pop('extent')), fields


def edited_scene(scene, removed, changed, added=(), *, size=(64, 64, 64), ground=False):
    if (not isinstance(size, (list, tuple)) or len(size) != 3
            or any(type(limit) is not int or not 1 <= limit <= MAX_STRUCTURE_SIDE for limit in size)):
        raise ValueError(f'편집 격자의 각 변은 1~{MAX_STRUCTURE_SIDE}블록 사이여야 합니다.')
    rows = scene['blocks']
    if (not isinstance(removed, list)
            or any(type(index) is not int or not 0 <= index < len(rows) for index in removed)):
        raise ValueError('제거한 블록 번호를 확인해 주세요.')
    exclusions = set(removed)
    if not isinstance(changed, list) or len(changed) > len(rows):
        raise ValueError('변경한 블록 재질을 확인해 주세요.')
    if not isinstance(added, (list, tuple)) or len(added) > size[0] * size[1] * size[2]:
        raise ValueError('추가한 블록을 확인해 주세요.')
    if type(ground) is not bool:
        raise ValueError('저장할 바닥 높이 옵션을 확인해 주세요.')
    materials = {}
    palette = list(scene['palette'])
    indices = {name: index for index, name in enumerate(palette)}

    def material_index(name):
        if (not isinstance(name, str) or not name.startswith('minecraft:')
                or name.removeprefix('minecraft:') not in EDIT_COLORS):
            raise ValueError('지원되는 블록 재질을 지정해 주세요.')
        if name not in indices:
            indices[name] = len(palette)
            palette.append(name)
        return indices[name]

    for item in changed:
        if not isinstance(item, list) or len(item) != 2:
            raise ValueError('변경한 블록 재질을 확인해 주세요.')
        index, name = item
        if type(index) is not int or not 0 <= index < len(rows):
            raise ValueError('변경한 블록 재질을 확인해 주세요.')
        materials[index] = material_index(name)
    blocks = [
        [*row[:3], materials.get(index, row[3]), *row[4:]]
        for index, row in enumerate(rows) if index not in exclusions
    ]
    occupied = {tuple(row[:3]) for row in blocks}
    if any(any(not 0 <= value < limit for value, limit in zip(point, size)) for point in occupied):
        raise ValueError('남은 블록이 편집 격자 범위를 벗어났습니다.')
    for item in added:
        if not isinstance(item, list) or len(item) != 4:
            raise ValueError('추가한 블록 좌표를 확인해 주세요.')
        coords = item[:3]
        if any(type(value) is not int or not 0 <= value < limit for value, limit in zip(coords, size)):
            raise ValueError('추가할 블록은 현재 격자 안에 있어야 합니다.')
        if tuple(coords) in occupied:
            raise ValueError('같은 좌표에 블록을 두 번 추가할 수 없습니다.')
        occupied.add(tuple(coords))
        blocks.append([*coords, material_index(item[3]), 'mesh'])
    if not blocks:
        raise ValueError('최소 한 블록을 남겨 주세요.')
    if ground:
        floor = min(row[1] for row in blocks)
        for row in blocks:
            row[1] -= floor
    return {**scene, 'palette': palette, 'blocks': blocks}


def make_server(examples: Path, port=8000, *, mesh_result=None):
    if not 0 <= port <= 65535:
        raise ValueError('port must be between 0 and 65535')
    catalog = ExampleCatalog(examples)
    if mesh_result is not None:
        try:
            catalog.add_mesh_result(mesh_result, first=True)
        except FileNotFoundError:
            raise ValueError('지정한 GLB 변환 결과 파일을 찾지 못했습니다.') from None
    web_root = Path(__file__).with_name('web').resolve()
    conversion_lock = Lock()

    class Handler(BaseHTTPRequestHandler):
        def send_bytes(self, status, content, content_type, *, filename=None):
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(content)))
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Cache-Control', 'no-store')
            if filename:
                self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
            self.end_headers()
            self.wfile.write(content)

        def send_json(self, status, value):
            self.send_bytes(status, json.dumps(value, ensure_ascii=False).encode(), 'application/json; charset=utf-8')

        def do_POST(self):
            route = urlsplit(self.path).path
            origin = self.headers.get('Origin')
            if origin is not None and origin != 'http://' + self.headers.get('Host', ''):
                self.send_json(403, {'error': '로컬 Photo2Craft 화면에서 실행해 주세요.'})
                return
            if route == '/api/convert':
                self.convert()
                return
            if route not in ('/api/resize', '/api/color-cleanup', '/api/export/java', '/api/export/blocks'):
                self.send_json(404, {'error': '페이지를 찾을 수 없습니다.'})
                return
            if self.headers.get_content_type() != 'application/json':
                self.send_json(415, {'error': 'JSON 편집 정보를 보내 주세요.'})
                return
            try:
                length = int(self.headers.get('Content-Length', '0'))
                limit = 4096 if route in ('/api/resize', '/api/color-cleanup') else 48 * 1024 * 1024
                if not 1 <= length <= limit:
                    raise ValueError('편집 정보 크기를 확인해 주세요.')
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict) or not isinstance(body.get('example'), str):
                    raise ValueError('작업할 GLB 결과를 지정해 주세요.')
                entry = catalog.entries.get(body['example'])
                if not entry or not entry.get('editable'):
                    self.send_json(404, {'error': '작업할 GLB 결과를 찾지 못했습니다.'})
                    return
                if route == '/api/resize':
                    with conversion_lock:
                        resized = catalog.resize(entry, body.get('extent'))
                    self.send_json(200, resized)
                    return
                if route == '/api/color-cleanup':
                    with conversion_lock:
                        suggestions = catalog.color_suggestions(entry['id'])
                    self.send_json(200, suggestions)
                    return
                edited = edited_scene(entry['scene'], body.get('removed'), body.get('materials', []),
                                      body.get('added', []), size=body.get('size', entry['size']),
                                      ground=body.get('ground', False))
                if route == '/api/export/blocks':
                    content = (json.dumps(edited, ensure_ascii=False) + '\n').encode('utf-8')
                    self.send_bytes(200, content, 'application/json', filename='blocks-edited.json')
                    return
                name = body.get('name', 'building')
                archive = datapack_zip(structure_nbt(edited), name)
            except ImportError:
                self.send_json(503, {'error': 'pip install -e ".[mesh]"로 변환 의존성을 설치해 주세요.'})
                return
            except (ValueError, OSError, UnicodeError) as exc:
                self.send_json(400, {'error': str(exc)})
                return
            self.send_bytes(200, archive, 'application/zip', filename=f'photo2craft-{name}.zip')

        def convert(self):
            try:
                content_type = self.headers.get_content_type()
                length = int(self.headers.get('Content-Length', '0'))
                if content_type == 'multipart/form-data':
                    if not 1 <= length <= 48 * 1024 * 1024:
                        raise ValueError('사진과 GLB의 합계는 48MB 이하여야 합니다.')
                    extent, fields = conversion_upload(self.rfile.read(length), self.headers['Content-Type'])
                    options = {'files': fields}
                elif content_type == 'application/json':
                    if not 1 <= length <= 4096:
                        raise ValueError('변환할 모델과 크기를 확인해 주세요.')
                    data = json.loads(self.rfile.read(length))
                    if not isinstance(data, dict):
                        raise ValueError('변환할 모델과 크기를 확인해 주세요.')
                    extent, options = data.get('extent'), {'building': data.get('building')}
                else:
                    self.send_json(415, {'error': '사진과 GLB 또는 변환 정보를 보내 주세요.'})
                    return
                with conversion_lock:
                    result = catalog.convert(extent, **options)
            except ImportError:
                self.send_json(503, {'error': 'pip install -e ".[mesh]"로 변환 의존성을 설치해 주세요.'})
                return
            except (ValueError, OSError, NotImplementedError) as exc:
                self.send_json(400, {'error': str(exc)})
                return
            self.send_json(200, result)

        def do_GET(self):
            path = unquote(urlsplit(self.path).path)
            if path == '/api/examples':
                self.send_json(200, catalog.listing())
            elif path.startswith('/api/examples/'):
                entry = catalog.entries.get(path.removeprefix('/api/examples/'))
                self.send_json(200 if entry else 404, entry or {'error': '예제를 찾을 수 없습니다.'})
            elif path.startswith('/api/inputs/'):
                asset = catalog.assets.get(path)
                try:
                    if asset is None:
                        raise FileNotFoundError
                    content, content_type = asset
                    content = content.read_bytes() if isinstance(content, Path) else content
                except OSError:
                    self.send_json(404, {'error': '입력 파일을 찾을 수 없습니다.'})
                    return
                self.send_bytes(200, content, content_type)
            else:
                asset = (web_root/('index.html' if path == '/' else path.lstrip('/'))).resolve()
                if not asset.is_relative_to(web_root) or not asset.is_file():
                    self.send_json(404, {'error': '페이지를 찾을 수 없습니다.'})
                    return
                content_type = 'text/javascript' if asset.suffix == '.js' else mimetypes.guess_type(asset.name)[0] or 'application/octet-stream'
                if content_type.startswith('text/'):
                    content_type += '; charset=utf-8'
                self.send_bytes(200, asset.read_bytes(), content_type)

        def log_message(self, fmt, *args):
            pass

    return ThreadingHTTPServer(('127.0.0.1', port), Handler)


def serve(examples: Path, port=8000, *, mesh_result=None):
    try:
        server = make_server(examples, port, mesh_result=mesh_result)
    except FileNotFoundError:
        raise ValueError('동봉 예제를 찾지 못했습니다. 저장소 루트에서 실행하거나 --examples 경로를 지정하세요.') from None
    with server:
        print(f'Photo2Craft: http://127.0.0.1:{server.server_port}  (Ctrl+C to stop)', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print('\nViewer stopped.', flush=True)
