import gzip
from io import BytesIO
import json
from struct import pack
from zipfile import ZipFile

import pytest

from photo2craft.java_export import datapack_zip, structure_nbt


def test_java_export_is_sparse_and_targets_installed_format():
    scene = {'format': 'photo2craft-blocks-v1',
             'palette': ['minecraft:oak_planks', 'minecraft:glass'],
             'blocks': [[0, 1, 0, 0], [4, 3, 2, 1]]}
    structure = structure_nbt(scene)
    raw = gzip.decompress(structure)
    assert b'DataVersion' + pack('>i', 5023) in raw
    assert b'size' + pack('>Bi3i', 3, 3, 5, 4, 3) in raw
    assert b'blocks' + pack('>Bi', 10, 2) in raw
    def state(block):
        encoded = block.encode('ascii')
        return b'\x08\x00\x02id' + pack('>H', len(encoded)) + encoded + b'\0'

    assert (b'palette' + pack('>Bi', 10, 2) + state('minecraft:glass')
            + state('minecraft:oak_planks')) in raw
    with ZipFile(BytesIO(datapack_zip(structure))) as archive:
        assert archive.read('data/photo2craft/structure/building.nbt') == structure
        metadata = json.loads(archive.read('pack.mcmeta'))['pack']
        assert metadata['min_format'] == metadata['max_format'] == [121, 0]
    with pytest.raises(ValueError):
        structure_nbt({**scene, 'blocks': [scene['blocks'][0]] * 2})
