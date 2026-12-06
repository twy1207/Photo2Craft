"""Write Photo2Craft block scenes as Java 26.3 structure NBT and data packs."""
import gzip
from io import BytesIO
import json
from pathlib import Path
import re
from struct import pack
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from .edit_materials import EDIT_COLORS

DATA_VERSION = 5023
PACK_VERSION = (121, 0)
NAME = re.compile(r'[a-z0-9_-]{1,48}')
MAX_STRUCTURE_SIDE = 96


def checked_blocks(scene):
    if not isinstance(scene, dict) or scene.get('format') != 'photo2craft-blocks-v1':
        raise ValueError('Photo2Craft 블록 JSON을 지정해 주세요.')
    palette, rows = scene.get('palette'), scene.get('blocks')
    if (not isinstance(palette, list) or not palette
            or any(not isinstance(block, str) or not block.startswith('minecraft:')
                   or block.removeprefix('minecraft:') not in EDIT_COLORS for block in palette)):
        raise ValueError('지원하는 Minecraft 블록 팔레트가 필요합니다.')
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_STRUCTURE_SIDE ** 3:
        raise ValueError('내보낼 블록은 1개 이상이어야 합니다.')
    blocks = {}
    for row in rows:
        if not isinstance(row, list) or len(row) < 4 or any(type(value) is not int for value in row[:4]):
            raise ValueError('블록 좌표 또는 재질 번호가 올바르지 않습니다.')
        x, y, z, index = row[:4]
        position = x, y, z
        if (not all(0 <= value < MAX_STRUCTURE_SIDE for value in position)
                or position in blocks or not 0 <= index < len(palette)):
            raise ValueError('중복 좌표, 격자 범위 또는 재질 번호를 확인해 주세요.')
        blocks[position] = palette[index]
    return blocks


def nbt_string(value):
    encoded = value.encode('ascii')
    return pack('>H', len(encoded)) + encoded


def named_tag(tag, name, payload):
    return bytes([tag]) + nbt_string(name) + payload


def int_tag(name, value):
    return named_tag(3, name, pack('>i', value))


def list_tag(name, element_tag, items):
    return named_tag(9, name, pack('>Bi', element_tag, len(items)) + b''.join(items))


def position_tag(name, values):
    return list_tag(name, 3, [pack('>i', value) for value in values])


def block_state(block):
    payload = named_tag(8, 'id', nbt_string(block))
    if block == 'minecraft:oak_leaves':
        # The shrub is placed without a trunk, so its leaves must persist.
        payload += named_tag(10, 'properties', named_tag(8, 'persistent', nbt_string('true')) + b'\0')
    return payload + b'\0'


def structure_nbt(scene):
    blocks = checked_blocks(scene)
    size = [max(pos[axis] for pos in blocks) + 1 for axis in range(3)]
    # In the front view, looking south (+Z), the viewer's right is Minecraft west (-X).
    blocks = {(size[0] - 1 - x, y, z): block for (x, y, z), block in blocks.items()}
    palette = sorted(set(blocks.values()))
    states = {block: index for index, block in enumerate(palette)}
    payload = b''.join((
        int_tag('DataVersion', DATA_VERSION),
        position_tag('size', size),
        # Java 26.3 decodes structure palette states with the lowercase id field.
        list_tag('palette', 10, [block_state(block) for block in palette]),
        list_tag('blocks', 10, [position_tag('pos', pos) + int_tag('state', states[blocks[pos]]) + b'\0'
                                for pos in sorted(blocks)]),
        list_tag('entities', 10, []),
        b'\0',
    ))
    return gzip.compress(named_tag(10, '', payload), mtime=0)


def datapack_zip(structure, name='building'):
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise ValueError('구조물 이름에는 소문자 영문, 숫자, 밑줄, 하이픈을 1~48자 사용해 주세요.')
    out = BytesIO()
    metadata = {'pack': {'description': f'Photo2Craft | photo2craft:{name} | Java Edition 26.3',
                         'min_format': PACK_VERSION, 'max_format': PACK_VERSION}}
    with ZipFile(out, 'w') as archive:
        for path, data in (('pack.mcmeta', json.dumps(metadata)),
                           (f'data/photo2craft/structure/{name}.nbt', structure)):
            archive.writestr(ZipInfo(path), data, compress_type=ZIP_DEFLATED)
    return out.getvalue()


def export_java(scene_path: Path, out: Path, name='building'):
    if out.exists():
        raise ValueError('새 Java 내보내기 폴더를 지정해 주세요.')
    scene = json.loads(scene_path.read_text(encoding='utf-8-sig'))
    structure = structure_nbt(scene)
    archive = datapack_zip(structure, name)
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.java-export-', dir=out.parent) as work:
        stage = Path(work) / 'result'
        stage.mkdir()
        (stage / f'{name}.nbt').write_bytes(structure)
        (stage / f'photo2craft-{name}.zip').write_bytes(archive)
        stage.rename(out)
    print(f'Java 26.3 - {out}  (/place template photo2craft:{name} ~ ~ ~)')
