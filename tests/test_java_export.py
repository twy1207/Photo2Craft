import gzip
from io import BytesIO
import json
from struct import pack
from zipfile import ZipFile

import pytest

from photo2craft.java_export import datapack_zip, structure_nbt
from photo2craft.server import edited_scene


def test_java_export_is_sparse_and_targets_installed_format():
    scene = {'format': 'photo2craft-blocks-v1',
             'palette': ['minecraft:oak_planks', 'minecraft:glass'],
             'blocks': [[1, 1, 0, 0], [4, 3, 2, 1]]}
    structure = structure_nbt(scene)
    raw = gzip.decompress(structure)
    assert b'DataVersion' + pack('>i', 5023) in raw
    assert b'size' + pack('>Bi3i', 3, 3, 5, 4, 3) in raw

    def row(x, y, z, index):
        return (b'\x09\x00\x03pos' + pack('>Bi3i', 3, 3, x, y, z)
                + b'\x03\x00\x05state' + pack('>i', index) + b'\0')

    # Preserve height and depth while putting the right-hand block on the west side.
    assert b'blocks' + pack('>Bi', 10, 2) + row(0, 3, 2, 0) + row(3, 1, 0, 1) in raw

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


def test_viewer_material_edits_and_removals_keep_original_palette_indices():
    scene = {'format': 'photo2craft-blocks-v1', 'palette': ['minecraft:oak_planks'],
             'blocks': [[0, 0, 0, 0, 'mesh'], [1, 0, 0, 0, 'mesh'], [2, 0, 0, 0, 'mesh']]}
    result = edited_scene(scene, [0], [[2, 'minecraft:glass']])
    assert scene['palette'] == ['minecraft:oak_planks']
    assert result['palette'] == ['minecraft:oak_planks', 'minecraft:glass']
    assert result['blocks'] == [[1, 0, 0, 0, 'mesh'], [2, 0, 0, 1, 'mesh']]
    assert b'minecraft:glass' in gzip.decompress(structure_nbt(result))
    with pytest.raises(ValueError):
        edited_scene(scene, [], [[0, 'minecraft:unknown']])


def test_export_marks_decorative_oak_leaves_persistent():
    scene = {'format': 'photo2craft-blocks-v1', 'palette': ['minecraft:oak_leaves'], 'blocks': [[0, 0, 0, 0]]}
    raw = gzip.decompress(structure_nbt(scene))
    assert b'\x0a\x00\x0aproperties\x08\x00\x0apersistent\x00\x04true' in raw


def test_export_accepts_brightness_edits_with_expanded_materials():
    scene = {'format': 'photo2craft-blocks-v1',
             'palette': ['minecraft:oak_planks', 'minecraft:glass'],
             'blocks': [[0, 0, 0, 0], [1, 0, 0, 1]]}
    brightened = edited_scene(scene, [], [[0, 'minecraft:birch_planks']])
    assert brightened['blocks'] == [[0, 0, 0, 2], [1, 0, 0, 1]]
    raw = gzip.decompress(structure_nbt(brightened))
    assert b'minecraft:birch_planks' in raw
    assert b'minecraft:glass' in raw


def test_foundation_export_adds_supported_coordinates_and_can_rebase_y():
    scene = {'format': 'photo2craft-blocks-v1', 'palette': ['minecraft:stone_bricks'],
             'blocks': [[0, 4, 0, 0, 'mesh'], [0, 5, 0, 0, 'mesh']]}
    result = edited_scene(scene, [], [], [[0, 3, 0, 'minecraft:stone_bricks']], size=(1, 6, 1), ground=True)
    assert [row[:4] for row in result['blocks']] == [[0, 1, 0, 0], [0, 2, 0, 0], [0, 0, 0, 0]]
    assert scene['blocks'][0][1] == 4
    for added in ([[1, 3, 0, 'minecraft:stone_bricks']], [[0, 4, 0, 'minecraft:stone_bricks']]):
        with pytest.raises(ValueError):
            edited_scene(scene, [], [], added, size=(1, 6, 1))


def test_resized_exports_and_named_packs_keep_distinct_structure_ids():
    scene = {'format': 'photo2craft-blocks-v1', 'palette': ['minecraft:bricks'], 'blocks': [[4, 0, 0, 0]]}
    resized = edited_scene(scene, [0], [], [[95, 0, 0, 'minecraft:bricks']], size=[96, 1, 1])
    structure = structure_nbt(resized)
    assert b'size' + pack('>Bi3i', 3, 3, 96, 1, 1) in gzip.decompress(structure)
    for name in ('gothic_house', 'ash-school'):
        with ZipFile(BytesIO(datapack_zip(structure, name))) as archive:
            assert archive.namelist() == ['pack.mcmeta', f'data/photo2craft/structure/{name}.nbt']
            assert f'photo2craft:{name}' in json.loads(archive.read('pack.mcmeta'))['pack']['description']
    with pytest.raises(ValueError):
        edited_scene(scene, [], [], size=[4, 1, 1])
    with pytest.raises(ValueError):
        edited_scene(scene, [], [], size=[97, 1, 1])
    with pytest.raises(ValueError):
        datapack_zip(structure, None)
