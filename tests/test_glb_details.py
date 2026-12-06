import pytest


def test_reviewed_door_does_not_cover_deeper_openings_steps_or_glass():
    np = pytest.importorskip('numpy')
    from photo2craft.glb_details import SurfaceDetail, supported_detail_cells

    occupied = np.zeros((8, 8, 9), dtype=bool)
    occupied[:, :, 4] = True
    occupied[3, 3, 1] = True
    occupied[4, 2, 4] = False
    occupied[4, 2, 7] = True
    depth = np.full((8, 8), 4.3)
    depth[4, 2] = 7.3
    colors = np.full(occupied.shape, 'white_concrete', dtype='<U19')
    colors[2, 3, 4] = 'glass'
    outline = [[250, 250], [625, 250], [625, 750], [250, 750]]
    detail = SurfaceDetail(id='door', kind='door', direction='front', material='gray_concrete',
                           depth_range=(4., 5.), outline_xy=outline)

    cells = supported_detail_cells(detail, outline, 1, occupied, {2: (depth, depth)}, colors, np.zeros_like(occupied))

    assert set(map(tuple, cells.tolist())) == ({(x, y, 4) for x in range(2, 5) for y in range(4, 6)}
                                               | {(4, 3, 4)})


def test_material_grid_preserves_the_full_terracotta_name():
    pytest.importorskip('numpy')
    from photo2craft.textures import material_grid

    grid = material_grid((1, 1, 1), [0], ['light_blue_terracotta'])

    assert grid[0, 0, 0] == 'light_blue_terracotta'


@pytest.mark.parametrize(('rgb', 'expected'), [((119, 128, 153), 'stone'), ((128, 132, 134), 'polished_andesite'),
                                                ((65, 65, 66), 'polished_deepslate'), ((0, 0, 0), 'black_concrete')])
def test_reviewed_door_tone_samples_only_the_supported_panel(rgb, expected):
    np = pytest.importorskip('numpy')
    from photo2craft.glb_details import sampled_door_tone
    from photo2craft.orthographic import BACKGROUND_RGB, FACES

    size = (4, 4, 3)
    outline = [[250, 250], [750, 250], [750, 750], [250, 750]]
    cells = np.array([(1, 2, 1), (1, 1, 1)])
    texture = np.full((48, 48, 3), (240, 102, 30), dtype=np.uint8)
    texture[12:36, 12:24] = rgb
    texture[12:18, 12:24] = BACKGROUND_RGB

    assert sampled_door_tone(texture, outline, cells, FACES['front'], size) == (expected, list(rgb))
