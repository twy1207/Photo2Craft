import pytest


def test_window_projection_paints_visible_wall_and_rejects_an_off_wall_outline():
    np = pytest.importorskip('numpy')
    from photo2craft.clay import RESOLUTION, clay_yaw, project
    from photo2craft.mesh import BlockGrid
    from photo2craft.windows import FacadeWindows, Wall, paint_windows

    shape = (20, 20, 20)
    grid = BlockGrid(np.diag([1, 1, -1]), np.full(3, -.5), 20, np.array(shape))
    occupied = np.zeros(shape, dtype=bool)
    occupied[2:18, 2:18, 14] = True
    material = np.full(shape, 'white_concrete', dtype='<U19')
    corners = np.array([[16, 16, 15], [4, 16, 15], [4, 4, 15], [16, 4, 15]])
    target = project(grid.world_points(corners), clay_yaw(0)) / (RESOLUTION - 1)
    wall = Wall(view=0, axis=2, side=1, level=14, corners=target)
    facade = FacadeWindows(
        wall=1, photo_corners=[(200, 200), (800, 200), (800, 800), (200, 800)],
        windows=[{'name': 'Triangle', 'polygon': [(340, 500), (660, 320), (660, 500)]},
                 {'name': 'Off wall', 'polygon': [(20, 40), (100, 40), (100, 100), (20, 100)]}],
    )
    painted, report = paint_windows(occupied, grid, material, [facade], {1: wall})

    assert report['applied'][0]['name'] == 'Triangle'
    assert report['applied'][0]['glass_blocks'] > 0
    assert report['applied'][0]['frame_blocks'] > 0
    assert report['skipped'][0]['reason'] == 'photo_outline_leaves_wall'
    assert set(painted[occupied]) == {'white_concrete', 'glass', 'black_concrete'}
    np.testing.assert_array_equal(painted[~occupied], material[~occupied])
