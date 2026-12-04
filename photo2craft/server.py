"""Loopback viewer for examples and locally converted buildings."""
from email import policy
from email.parser import BytesParser
import json
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from urllib.parse import unquote, urlsplit
from uuid import uuid4

from .compile import COLORS
from .java_export import datapack_zip, structure_nbt
from .model import parse_plan_json
from .pipeline import compile_document


def warning_labels(warnings):
    labels = []
    for warning in warnings:
        if 'roof lost' in warning:
            label = '얇은 지붕 일부가 블록 크기 때문에 생략됐습니다.'
        elif 'face cells painted' in warning:
            label = '창·패널 일부가 다른 구조와 겹칩니다.'
        elif 'clipped' in warning:
            label = '추가 부품의 크기를 기본 건물 범위에 맞췄습니다.'
        elif 'hidden' in warning or 'overwritten' in warning:
            label = '일부 부품이 가려지거나 다른 부품에 덮였습니다.'
        else:
            label = '일부 구조가 단순화됐습니다. 원본 사진과 비교해 주세요.'
        if label not in labels:
            labels.append(label)
    return labels


class ExampleCatalog:
    def __init__(self, examples: Path):
        root = examples.resolve()
        local_meshes = root.parent / '.local' / 'trellis'
        # The first available result for a building is its default size.
        mesh_directories = {
            'gothic': (
                ('gothic-regen', 'gothic-clay-512-review'),
                ('gothic', 'gothic-block-check'),
            ),
            'schroder': (
                ('schroder-64', 'schroder-block-review-64'),
                ('schroder', 'schroder-block-review'),
                ('schroder-56', 'schroder-block-review-56'),
            ),
        }
        definitions = [
            ('gothic-base', 'gothic', '박공지붕 주택', '기본 결과',
             'gothic/run-04/plan.json', 'gothic/run-04/input.jpg', 'gothic/source.json'),
            ('gothic-attached', 'gothic', '박공지붕 주택', '부품 추가',
             'frozen-baseline-20261123/run/plan.json', 'gothic/run-04/input.jpg', 'gothic/source.json'),
            ('schroder-base', 'schroder', '비대칭 평지붕 건물', '기본 결과',
             'schroder/replay-01/plan.json', 'schroder/run-01/input.jpg', 'schroder/source.json'),
        ]
        self.entries, self.photos, self.mesh_assets, self.sources = {}, {}, {}, {}
        loaded_meshes = set()
        for key, building, title, variant, plan_file, photo_file, credit_file in definitions:
            if building in loaded_meshes:
                continue
            photo_credit = json.loads((root/credit_file).read_text(encoding='utf-8'))
            credit = {k: photo_credit[k] for k in ('author', 'license', 'page')}
            for result_id, folder in mesh_directories[building]:
                found = False
                for suffix in ('-smooth', '-final', '-planar', '-polished', ''):
                    mesh_directory = local_meshes / f'{folder}{suffix}'
                    if (mesh_directory / 'mesh-review.json').is_file():
                        self.add_mesh_result(mesh_directory, building=building, result_id=result_id,
                                             title=title, credit=credit)
                        loaded_meshes.add(building)
                        found = True
                        break
                if found and building == 'gothic':
                    break
            if building in loaded_meshes:
                continue

            plan, result, _ = compile_document(parse_plan_json((root/plan_file).read_text(encoding='utf-8')))
            self.photos[key] = (root/photo_file).read_bytes()
            self.entries[key] = {
                'id': key, 'building': building, 'title': title, 'variant': variant,
                'view': plan.view, 'photo': f'/api/photos/{key}.jpg',
                'credit': credit,
                'size': [max(p[i] for p in result.blocks)+1 for i in range(3)],
                'block_count': len(result.blocks), 'warning_count': len(result.warnings),
                'notes': ['저장된 Gemini 계획으로 만든 예제입니다.', *warning_labels(result.warnings)],
                'scene': result.as_dict(),
                'colors': {f'minecraft:{name}': value for name, value in COLORS.items()},
            }
        bundled = root / 'gothic-mesh'
        if (bundled / 'mesh-review.json').is_file():
            credit = json.loads((bundled / 'source.json').read_text(encoding='utf-8'))
            self.add_mesh_result(bundled, building='gothic-mesh', title='고딕 주택 GLB 예제',
                                 credit=credit, first=True)
            if (bundled / 'model.glb').is_file() and (bundled / 'photo.jpg').is_file():
                self.sources['gothic-mesh'] = (bundled / 'photo.jpg', bundled / 'model.glb')

    def listing(self):
        return {'examples': [
            {**{k: entry.get(k) for k in ('id', 'building', 'title', 'variant', 'extent')},
             'convertible': entry['building'] in self.sources}
            for entry in self.entries.values()
        ]}

    def add_mesh_result(self, directory: Path, *, building='mesh', title='GLB 변환 결과',
                        credit=None, result_id=None, first=False):
        root = directory.resolve()
        result_id = result_id or building
        assets = {}

        def read(name):
            file = (root / name).resolve()
            if not file.is_relative_to(root):
                raise ValueError('비교 이미지가 변환 결과 폴더를 벗어납니다.')
            return file.read_bytes()

        def asset(name, content_type):
            url = f'/api/mesh/{result_id}/{name}'
            assets[url] = (read(name), content_type)
            return url

        report = json.loads(read('mesh-review.json'))
        if not isinstance(report, dict) or report.get('format') != 'photo2craft-mesh-review-v1':
            raise ValueError('지원되는 GLB 변환 결과를 지정해 주세요.')
        size = report.get('size')
        if not isinstance(size, list) or len(size) != 3 or not all(type(v) is int and 1 <= v <= 64 for v in size):
            raise ValueError('블록 격자 크기를 확인할 수 없습니다.')

        photo_names = {'photo.jpg': 'image/jpeg', 'photo.png': 'image/png', 'photo.webp': 'image/webp'}
        photo_name = report.get('photo')
        if photo_name is not None and photo_name not in photo_names:
            raise ValueError('지원되는 원본 사진 형식을 지정해 주세요.')
        photo = None if photo_name is None else asset(photo_name, photo_names[photo_name])

        views = []
        for view in report['views']:
            index = view['index']
            if type(index) is not int or not 0 <= index < 8:
                raise ValueError('Clay 시점 번호가 올바르지 않습니다.')
            views.append({**view, 'url': asset(f'clay/view-{index:02d}.jpg', 'image/jpeg')})

        variants = [('after', 'blocks.json', '기본 변환')]
        if (root / 'blocks-before.json').is_file():
            variants = [('after', 'blocks.json', '보정 후'), ('before', 'blocks-before.json', '보정 전')]
        elif (root / 'blocks-foundation.json').is_file():
            variants = [('after', 'blocks-foundation.json', '보정 후'), ('before', 'blocks.json', '보정 전')]
        entries = {}
        for version, filename, variant in variants:
            key = f'{result_id}-{version}'
            scene = json.loads(read(filename))
            if not isinstance(scene, dict) or scene.get('format') != 'photo2craft-blocks-v1' or not scene.get('blocks'):
                raise ValueError('블록 데이터 형식을 확인할 수 없습니다.')
            source = 'TRELLIS.2 GLB' if credit else 'GLB'
            notes = [f'{source}의 텍스처를 마인크래프트 블록으로 매칭했습니다.' if report.get('texture_sampled')
                     else f'{source}의 표면을 흰색 콘크리트 블록으로 옮겼습니다.']
            if version == 'after' and report.get('photo_layout'):
                notes = ['원본 사진을 기준으로 부위별 재질과 직선 창틀을 배치했습니다.']
            if version == 'after' and (facade := report.get('facade_review')):
                count = len(report.get('windows', {}).get('applied', []))
                reference = '로컬 GLB 미리보기' if report.get('view_source') == 'local_glb' else 'Clay'
                notes = [f'사진과 {reference}를 검토해 유리창 {count}곳을 배치했습니다.']
                passages = len(facade['measured_through_openings'])
                entrances = sum(item['method'] == 'open_entrance' for item in facade['confirmed_openings'])
                held = len(facade['unresolved']) + len(report.get('windows', {}).get('skipped', []))
                notes.append(f'관통부 {passages}곳, 열린 입구 {entrances}곳을 보호했습니다. 후보 {held}곳을 보류했습니다.')
            if version == 'after' and report.get('gemini', {}).get('source') == 'api':
                notes.append('Gemini가 검토한 최종 결과입니다.')
            if (version == 'after' and not report.get('facade_review')
                    and (windows := report.get('windows', {}).get('applied'))):
                notes.append(f'원본 사진에서 창문 {len(windows)}개를 옮겼습니다.')
            correction = report.get('correction')
            if version == 'after' and correction and any(correction.values()):
                notes.append(f"자동 보정에서 블록 {correction['added']}개를 추가하고 {correction['removed']}개를 제거했습니다.")
            if version == 'after' and (floor := report.get('floor_correction')):
                notes.append(f"지정한 바닥 구역에 블록 {floor['added']}개를 채웠습니다.")
            if filename == 'blocks-foundation.json':
                notes.append('벽 아래에 남은 바닥 틈을 메운 실험 결과입니다.')
            entries[key] = {
                'id': key, 'building': building, 'title': title, 'variant': variant,
                'view': 'front_right', 'photo': photo, 'credit': credit, 'size': size, 'extent': max(size),
                'block_count': len(scene['blocks']), 'warning_count': len(scene.get('warnings', [])),
                'notes': notes, 'scene': scene,
                'colors': {f'minecraft:{name}': value for name, value in COLORS.items()},
                'clay': views, 'clay_camera': report.get('camera'), 'clay_source': report.get('view_source'),
                'editable': True,
            }
        self.mesh_assets.update(assets)
        self.entries = {**entries, **self.entries} if first else {**self.entries, **entries}

    def convert(self, extent, *, building=None, files=None):
        from .mesh import write_review

        if type(extent) is not int or not 16 <= extent <= 64:
            raise ValueError('최장변은 16~64블록 사이로 지정해 주세요.')
        if files is None:
            if not isinstance(building, str) or building not in self.sources:
                raise ValueError('사진과 GLB를 먼저 열어 주세요.')
            source = self.sources[building]
            title = next(entry['title'] for entry in self.entries.values() if entry['building'] == building)
        else:
            source = files['photo'], files['mesh']
            building = f'upload-{uuid4().hex}'
            count = sum(key.startswith('upload-') for key in self.sources)
            title = f'내 건축물 {count + 1}'
        result_id = f'{building}-converted-{extent}'
        selection = {'building': building, 'extent': extent, 'example': result_id + '-after'}
        if selection['example'] in self.entries:
            return selection
        with TemporaryDirectory(prefix='photo2craft-convert-') as temporary:
            work = Path(temporary)
            photo, mesh = work / 'photo', work / 'model.glb'
            for data, path in zip(source, (photo, mesh)):
                path.write_bytes(data.read_bytes() if isinstance(data, Path) else data)
            result = work / 'result'
            write_review(mesh, result, photo=photo, extent=extent)
            credit = next((entry['credit'] for entry in self.entries.values()
                           if entry['building'] == building and entry.get('credit')), None)
            self.add_mesh_result(result, building=building, result_id=result_id, title=title, credit=credit)
        self.sources.setdefault(building, source)
        return selection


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
    rows = scene['blocks']
    if (not isinstance(removed, list)
            or any(type(index) is not int or not 0 <= index < len(rows) for index in removed)):
        raise ValueError('제거한 블록 번호를 확인해 주세요.')
    exclusions = set(removed)
    if not isinstance(changed, list) or len(changed) > len(rows):
        raise ValueError('변경한 블록 재질을 확인해 주세요.')
    if not isinstance(added, (list, tuple)) or len(added) > 64 ** 3:
        raise ValueError('추가한 블록을 확인해 주세요.')
    if type(ground) is not bool:
        raise ValueError('저장할 바닥 높이 옵션을 확인해 주세요.')
    materials = {}
    palette = list(scene['palette'])
    indices = {name: index for index, name in enumerate(palette)}

    def material_index(name):
        if (not isinstance(name, str) or not name.startswith('minecraft:')
                or name.removeprefix('minecraft:') not in COLORS):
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
            if route not in ('/api/export/java', '/api/export/blocks'):
                self.send_json(404, {'error': '페이지를 찾을 수 없습니다.'})
                return
            if self.headers.get_content_type() != 'application/json':
                self.send_json(415, {'error': 'JSON 편집 정보를 보내 주세요.'})
                return
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 1 <= length <= 16 * 1024 * 1024:
                    raise ValueError('편집 정보 크기를 확인해 주세요.')
                body = json.loads(self.rfile.read(length))
                if not isinstance(body, dict) or not isinstance(body.get('example'), str):
                    raise ValueError('내보낼 결과를 지정해 주세요.')
                entry = catalog.entries.get(body['example'])
                if not entry or not entry.get('editable'):
                    self.send_json(404, {'error': '내보낼 수 있는 GLB 결과를 찾지 못했습니다.'})
                    return
                edited = edited_scene(entry['scene'], body.get('removed'), body.get('materials', []),
                                      body.get('added', []), size=entry['size'], ground=body.get('ground', False))
                if route == '/api/export/blocks':
                    content = (json.dumps(edited, ensure_ascii=False) + '\n').encode('utf-8')
                    self.send_bytes(200, content, 'application/json', filename='blocks-edited.json')
                    return
                archive = datapack_zip(structure_nbt(edited))
            except (ValueError, UnicodeError) as exc:
                self.send_json(400, {'error': str(exc)})
                return
            self.send_bytes(200, archive, 'application/zip', filename='photo2craft-building.zip')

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
            elif path.startswith('/api/photos/'):
                photo = catalog.photos.get(path.removeprefix('/api/photos/').removesuffix('.jpg'))
                if photo:
                    self.send_bytes(200, photo, 'image/jpeg')
                else:
                    self.send_json(404, {'error': '사진을 찾을 수 없습니다.'})
            elif path in catalog.mesh_assets:
                self.send_bytes(200, *catalog.mesh_assets[path])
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
