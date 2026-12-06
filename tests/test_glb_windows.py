import json

import pytest


def test_glb_window_keeps_foreground_posts_and_rejects_an_overlapping_cut():
    np = pytest.importorskip('numpy')
    from photo2craft.glb_windows import GLBWindow, apply_glb_windows

    original = np.zeros((10, 10, 8), dtype=bool)
    original[:, :, 3] = True
    original[4, 2:7, 0] = True
    original[4, 2, :4] = True
    materials = np.full(original.shape, 'white_concrete', dtype='<U19')
    front = np.full((10, 10), 3.2)
    front[3:6, 3:7] = 3.8
    side = np.full((10, 8), np.inf)
    side[:, 3] = .5
    depths = {0: (side, side), 2: (front, front)}
    outline = [(300, 300), (600, 300), (600, 700), (300, 700)]
    windows = [GLBWindow(id=name, direction='front', outline_xy=outline) for name in ('first', 'repeat')]

    result, colors, records = apply_glb_windows(original, depths, materials, windows)

    assert [record['status'] for record in records] == ['applied', 'held']
    assert records[1]['reason'] == 'protected_air_or_overlap'
    assert records[0]['visible_glass_blocks'] == 8
    assert (colors[3:6, 3:7, 4] == 'glass').all()
    assert not result[3:6, 3:7, 3].any()
    assert result[4, 2:7, 0].all()


def test_glb_window_does_not_fill_protected_air():
    np = pytest.importorskip('numpy')
    from photo2craft.glb_windows import GLBWindow, opening_cells

    original = np.zeros((10, 10, 8), dtype=bool)
    original[:, :, 3] = True
    materials = np.full(original.shape, 'white_concrete', dtype='<U19')
    front = np.full((10, 10), 3.2)
    front[3:6, 3:7] = 3.8
    protected = np.zeros_like(original)
    protected[4, 4, 4] = True
    outline = [(300, 300), (600, 300), (600, 700), (300, 700)]
    window = GLBWindow(id='window', direction='front', outline_xy=outline)

    with pytest.raises(ValueError, match='protected_air_or_overlap'):
        opening_cells(window, original, {2: (front, front)}, original, materials, protected, np.zeros_like(original))


def test_resizing_reapplies_a_reviewed_window_with_surface_glass_when_shallow(tmp_path):
    np = pytest.importorskip('numpy')
    from photo2craft.glb_windows import reapply_reviewed_windows

    original = np.zeros((32, 24, 16), dtype=bool)
    original[:, :, 6] = True
    materials = np.full(original.shape, 'white_concrete', dtype='<U19')
    front = np.full((32, 24), 6.2)
    side = np.full((24, 16), np.inf)
    side[:, 6] = .5
    depths = {0: (side, side), 2: (front, front)}
    reference = tmp_path / 'window-reference.json'
    reference.write_text(json.dumps({
        'mesh_sha256': 'a' * 64, 'front_yaw': 0, 'extent': 16, 'size': [16, 12, 8],
        'windows': {'applied': [{'id': 'window', 'direction': 'front', 'wall_depth': 3,
                                 'outline_xy': [[250, 250], [500, 250], [500, 500], [250, 500]]}]},
    }), encoding='utf-8')

    occupied, colors, report = reapply_reviewed_windows(reference, 'a' * 64, 0, 32, original, depths,
                                                        original, materials)

    assert np.array_equal(occupied, original)
    assert (materials == 'white_concrete').all()
    assert (colors[8:16, 12:18, 6] == 'glass').all()
    assert report['applied'][0]['method'] == 'surface'
    assert reapply_reviewed_windows(reference, 'b' * 64, 0, 32, original, depths, original, materials)[2] == {}
def test_thin_trim_uses_wall_color_but_preserves_deep_edges_and_doors():
    np = pytest.importorskip('numpy')
    from PIL import Image
    from photo2craft.glb_windows import suppress_thin_window_frames
    from photo2craft.orthographic import CELL_PIXELS, FACES

    extent = 12
    occupied = np.zeros((extent, extent, 6), dtype=bool)
    occupied[:, :, 3] = True
    materials = np.full(occupied.shape, 'white_concrete', dtype='U21')
    face = FACES['front']
    depth = np.full((extent, extent), 3.2)
    pane = {'direction': 'front', 'status': 'applied',
            'outline_xy': [[333, 333], [667, 333], [667, 667], [333, 667]]}
    trim, recess, door = face.cells(np.array([3, 3, 3]), np.array([4, 5, 6]), 3, occupied.shape)
    materials[tuple(np.array([trim, recess, door]).T)] = 'black_concrete'
    depth[tuple(recess[:2])] = 3.9
    protected = np.zeros_like(occupied)
    protected[tuple(door)] = True
    pixels = np.full((extent * CELL_PIXELS, extent * CELL_PIXELS, 3), 220, dtype=np.uint8)
    pixels[3*CELL_PIXELS:3*CELL_PIXELS + CELL_PIXELS//2, 4*CELL_PIXELS:7*CELL_PIXELS] = 24

    colors, changed = suppress_thin_window_frames(
        occupied, {2: (depth, depth)}, materials, [pane], {'front': Image.fromarray(pixels)}, protected=protected,
    )

    assert changed == 1
    assert colors[tuple(trim)] == 'white_concrete'
    assert colors[tuple(recess)] == colors[tuple(door)] == 'black_concrete'
