import json
from types import SimpleNamespace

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


def test_small_wall_grid_window_keeps_texture_without_adding_glass():
    np = pytest.importorskip('numpy')
    from photo2craft.photo_layout import PhotoLayout, apply_photo_layout
    from photo2craft.windows import Wall

    occupied = np.zeros((10, 10, 10), dtype=bool)
    occupied[1:9, 1:9, 5] = True
    texture = np.full(occupied.shape, 'stone_bricks', dtype='<U19')
    walls = {1: Wall(0, 2, 0, 5, np.zeros((4, 2)), (1, 9, 1, 9))}
    layout = PhotoLayout(wall_material='white_concrete', base_material='gray_concrete',
                         roof_material='deepslate_tiles', roofs=[], walls=[{
                             'wall': 1, 'material': 'white_concrete', 'windows': [
                                 {'name': 'Small window', 'shape': 'rectangle', 'bounds': [300, 400, 351, 450]},
                             ],
                         }])
    final, before, colors, report, _ = apply_photo_layout(occupied, {}, [], walls, [], layout,
                                                         align_walls=False, texture=texture)

    np.testing.assert_array_equal(final, occupied)
    assert not report['applied']
    assert report['skipped'][0]['reason'] == 'window_too_small'
    assert report['skipped'][0]['preserved_texture_blocks'] == 1
    assert np.count_nonzero(before != colors) == 1
    assert 'glass' not in colors[occupied]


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


def test_saved_photo_layout_keeps_valid_windows_from_an_oversized_wall_response():
    np = pytest.importorskip('numpy')
    from photo2craft.photo_layout import read_photo_layout
    from photo2craft.windows import Wall

    valid = [{'name': f'Window {i}', 'shape': 'rectangle', 'bounds': [0, 0, 20, 20]} for i in range(20)]
    reversed_bounds = {'name': 'Reversed', 'shape': 'rectangle', 'bounds': [40, 0, 20, 20]}
    payload = {'wall_material': 'bricks', 'base_material': 'stone_bricks', 'roof_material': 'deepslate_tiles',
               'roofs': [], 'walls': [{'wall': 1, 'material': 'bricks', 'windows': [*valid, reversed_bounds]},
                                      {'wall': 2, 'material': 'bricks', 'windows': [valid[0]]}]}
    response = {'candidates': [{'finishReason': 'STOP', 'content': {'parts': [{'text': json.dumps(payload)}]}}]}
    walls = {1: Wall(4, 2, 0, 5, np.zeros((4, 2)), (0, 20, 0, 24))}

    layout, skipped = read_photo_layout(response, walls)

    assert len(layout.walls) == 1
    assert [window.name for window in layout.walls[0].windows] == [window['name'] for window in valid]
    assert layout.wall_material == 'bricks'
    assert skipped == [
        {'wall': 1, 'index': 21, 'name': 'Reversed', 'reason': 'invalid_window_proposal', 'fields': ['bounds'], 'view': 4},
        {'wall': 2, 'name': 'Window 0', 'shape': 'rectangle', 'reason': 'unknown_window_wall'},
    ]


def test_window_rows_follow_close_sills_and_tops_when_row_numbers_conflict():
    np = pytest.importorskip('numpy')
    from photo2craft.photo_layout import PhotoWindow, grouped_sills
    from photo2craft.windows import Wall

    wall = Wall(4, 2, 0, 5, np.zeros((4, 2)), (0, 20, 0, 24))
    windows = [
        PhotoWindow(name='Ground left', shape='rectangle', bounds=(100, 140, 260, 310), row=1),
        PhotoWindow(name='Ground right', shape='rectangle', bounds=(380, 160, 540, 330), row=2),
        PhotoWindow(name='Upper left', shape='rectangle', bounds=(100, 490, 260, 660), row=1),
        PhotoWindow(name='Upper right', shape='rectangle', bounds=(380, 510, 540, 680), row=2),
    ]

    assert grouped_sills(windows, wall) == {0: (150, 320), 1: (150, 320), 2: (500, 670), 3: (500, 670)}


def test_glazing_overrides_surface_material_without_flattening_a_recess():
    np = pytest.importorskip('numpy')
    from photo2craft.photo_layout import PhotoLayout, apply_photo_layout
    from photo2craft.windows import Wall

    shape = (14, 14, 12)
    occupied = np.zeros(shape, dtype=bool)
    occupied[2:12, 2:12, 4] = True
    occupied[5:8, 5:9, 4] = False
    occupied[5:8, 5:9, 6] = True
    occupied[4, 5:9, 5:7] = True
    depths = {axis: [np.full(tuple(n for i, n in enumerate(shape) if i != axis), np.inf)
                     for _ in range(2)] for axis in range(3)}
    walls = {1: Wall(4, 2, 0, 4, np.zeros((4, 2)), (2, 12, 2, 12))}
    layout = PhotoLayout(wall_material='bricks', base_material='stone_bricks', roof_material='deepslate_tiles',
                         roofs=[], walls=[{'wall': 1, 'material': 'bricks', 'windows': [
        {'name': 'door_1', 'feature': 'window', 'shape': 'rectangle', 'bounds': [0, 200, 190, 800]},
        {'name': 'Conflicting opaque patch', 'feature': 'opaque_panel', 'shape': 'rectangle', 'bounds': [600, 300, 700, 700]},
        {'name': 'Recessed window', 'shape': 'rectangle', 'bounds': [200, 200, 800, 800],
         'glazing_bounds': [300, 300, 700, 700], 'frame_material': 'light_gray_concrete'},
    ]}])

    final, before, colors, details, _ = apply_photo_layout(occupied, depths, [], walls, [], layout)

    np.testing.assert_array_equal(final, occupied)
    assert np.all(before[5:8, 5:9, 6] == 'bricks')
    assert np.all(colors[5:8, 5:9, 6] == 'glass')
    assert np.all(colors[8, 5:9, 4] == 'glass')
    assert np.all(colors[4, 4:10, 4] == 'light_gray_concrete')
    assert details['applied'][0]['glass_blocks'] == 16
    assert details['applied'][0]['recessed_glass_blocks'] == 12
    assert [item['reason'] for item in details['skipped']] == ['not_a_window', 'window_overlaps_another']


def test_optional_window_style_falls_back_when_the_pane_bounds_are_invalid():
    pytest.importorskip('numpy')
    from photo2craft.photo_layout import PhotoWindow

    window = PhotoWindow(name='Window', shape='rectangle', bounds=[120, 100, 860, 900],
                         glazing_bounds=[0, 100, 700, 900], frame_material='unknown')

    assert window.glazing_bounds is None
    assert window.frame_material is None

    bounds = [120, 100, 860, 900]
    framed = PhotoWindow(name='Framed', shape='rectangle', bounds=bounds, glazing_bounds=bounds,
                         frame_material='black_concrete')
    frameless = PhotoWindow(name='Frameless', shape='rectangle', bounds=bounds, glazing_bounds=bounds)

    assert framed.glazing_bounds == framed.bounds
    assert frameless.glazing_bounds == frameless.bounds


def test_staged_window_review_reuses_photo_after_a_clay_failure(tmp_path, monkeypatch):
    pytest.importorskip('numpy')
    from photo2craft import photo_review
    from photo2craft.photo_layout import ProjectedPhotoLayout

    def reply(payload):
        return {'candidates': [{'finishReason': 'STOP', 'content': {'parts': [{'text': json.dumps(payload)}]}}]}

    photo = tmp_path / 'photo.jpg'
    photo.write_bytes(b'test photo bytes')
    clay = tmp_path / 'clay'
    clay.mkdir()
    (clay / 'view-04.jpg').write_bytes(b'test clay bytes')
    photo_shape = [[100, 450], [280, 450], [280, 680], [100, 680]]
    clay_shape = [[300, 550], [480, 550], [480, 700], [300, 700]]
    source = reply({'wall_material': 'bricks', 'base_material': 'stone_bricks', 'roof_material': 'deepslate_tiles',
                    'windows': [{'photo_outline_xy': photo_shape, 'trim_color': '#dac796'},
                                {'photo_outline_xy': photo_shape, 'trim_color': None},
                                {'photo_outline_xy': photo_shape, 'trim_color': None}]})
    fake_match = {'wall': None, 'view': 4, 'clay_outline_xy': clay_shape}
    matches = reply({'walls': [{'wall': 1, 'photo_corners_xy': photo_shape}], 'windows': [
        {'id': 'F1', 'wall': 1, 'view': 4, 'clay_outline_xy': None},
        {'id': 'F2', **fake_match},
        {'id': 'unknown', **fake_match},
    ]})
    walls = {1: SimpleNamespace(view=4)}
    calls = []

    def request_source(path):
        calls.append('photo')
        return source

    def request_clay(directory, views, walls, windows):
        assert list(windows) == ['F1', 'F2', 'F3']
        calls.append('clay')
        if calls.count('clay') == 1:
            raise ValueError('connection failed')
        return matches

    monkeypatch.setattr(photo_review, 'request_source', request_source)
    monkeypatch.setattr(photo_review, 'request_clay', request_clay)
    with pytest.raises(ValueError, match='connection failed'):
        photo_review.request_projected_review(tmp_path, [4], walls, 'mesh hash')

    bundle = photo_review.request_projected_review(tmp_path, [4], walls, 'mesh hash')
    inputs = photo_review.review_inputs(tmp_path, [4], 'mesh hash')
    skipped = []
    merged, counts = photo_review.merge_projected_review(bundle, inputs, walls, skipped)
    windows = ProjectedPhotoLayout.model_validate(merged).model_dump(mode='json')['features']

    assert calls == ['photo', 'clay', 'clay']
    assert counts == {'photo_windows': 3, 'clay_matches': 1, 'landmark_matches': 1}
    assert [window['photo_outline_xy'] for window in windows] == [photo_shape] * 3
    assert [window['trim_color'] for window in windows] == ['#dac796', None, None]
    assert [window['clay_outline_xy'] for window in windows] == [None, clay_shape, None]
    assert [window['wall'] for window in windows] == [1, None, None]
    assert [window['view'] for window in windows] == [4, 4, None]
    assert skipped == [{'name': 'unknown', 'stage': 'clay', 'reason': 'unknown_or_duplicate_window'}]
    with pytest.raises(ValueError, match='GLB'):
        photo_review.merge_projected_review(bundle, {**inputs, 'mesh_sha256': 'different mesh'}, {}, [])
