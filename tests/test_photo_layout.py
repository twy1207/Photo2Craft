import pytest


def test_photo_layout_uses_one_wall_material_and_aligns_window_rows():
    np = pytest.importorskip('numpy')
    from photo2craft.photo_layout import PhotoLayout, apply_photo_layout
    from photo2craft.windows import Wall

    shape = (22, 14, 16)
    occupied = np.zeros(shape, dtype=bool)
    occupied[2:20, 2:13, 5] = True
    depths = {axis: [np.full(tuple(n for i, n in enumerate(shape) if i != axis), np.inf)
                     for _ in range(2)] for axis in range(3)}
    walls = {1: Wall(0, 2, 0, 5, np.zeros((4, 2)), (2, 20, 2, 13))}
    layout = PhotoLayout(
        wall_material='white_concrete', base_material='light_gray_concrete', roof_material='deepslate_tiles', roofs=[],
        walls=[{'wall': 1, 'material': 'white_concrete', 'windows': [
            {'name': 'Left glass', 'shape': 'rectangle', 'bounds': [100, 300, 380, 680], 'row': 1},
            {'name': 'Dark panel', 'feature': 'opaque_panel', 'shape': 'rectangle',
             'bounds': [380, 310, 570, 690], 'row': 1},
            {'name': 'Right glass', 'shape': 'rectangle', 'bounds': [570, 320, 840, 700], 'row': 1},
        ]}],
    )
    final, before, materials, details, _ = apply_photo_layout(occupied, depths, [], walls, [], layout)

    np.testing.assert_array_equal(final, occupied)
    assert set(before[occupied]) == {'white_concrete'}
    assert set(materials[occupied]) == {'white_concrete', 'black_concrete', 'glass'}
    assert not details['skipped']
    shapes = details['applied'] + details['panels']
    assert len(shapes) == 3
    assert len({(part['grid_bounds'][1], part['grid_bounds'][3]) for part in shapes}) == 1
    assert all(part['plane'] == 5 for part in shapes)
    assert details['panels'][0]['glass_blocks'] == 0


def test_triangular_opening_has_one_monotonic_slope_on_a_mirrored_wall():
    np = pytest.importorskip('numpy')
    from photo2craft.photo_layout import PhotoWindow, window_grid
    from photo2craft.windows import Wall

    wall = Wall(0, 2, 0, 5, np.zeros((4, 2)), (2, 20, 2, 13), reverse_u=True)
    detail = PhotoWindow(name='Clerestory', shape='rises_right', bounds=(150, 280, 920, 780))
    cells, _ = window_grid(detail, wall)
    heights = [cells[cells[:, 0] == u, 1].max() for u in np.unique(cells[:, 0])]
    assert heights[0] > heights[-1]
    assert set(np.diff(heights)) <= {-1, 0}
