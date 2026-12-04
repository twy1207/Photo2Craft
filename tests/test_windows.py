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


def test_photo_clay_keeps_thin_glazing_and_reaches_the_connected_gable():
    np = pytest.importorskip('numpy')
    from photo2craft.clay import RESOLUTION, clay_yaw, project
    from photo2craft.mesh import BlockGrid
    from photo2craft.photo_layout import ProjectedPhotoLayout, paint_projected_windows
    from photo2craft.windows import Wall

    shape = (20, 20, 20)
    grid = BlockGrid(np.diag([1, 1, -1]), np.full(3, -.5), 20, np.array(shape))
    occupied = np.zeros(shape, dtype=bool)
    occupied[2:18, 2:10, 14] = True
    for y in range(10, 17):
        occupied[y - 7:27 - y, y, 14] = True
    occupied[4:7, 17:20, 14] = True
    before = np.full(shape, 'white_concrete', dtype='<U19')

    def screen(points):
        return project(grid.world_points(np.asarray(points)), clay_yaw(0)) / (RESOLUTION - 1)

    def feature(name, outline):
        clay = np.rint(screen(outline) * 1000).astype(int).tolist()
        return {'id': name, 'wall': 1, 'view': 0, 'photo_outline_xy': clay,
                'clay_outline_xy': clay, 'trim_color': '#24282c'}

    corners = screen([(16, 10, 15), (4, 10, 15), (4, 3, 15), (16, 3, 15)])
    wall = Wall(0, 2, 1, 14, corners, (2, 18, 2, 10))
    layout = ProjectedPhotoLayout(
        wall_material='white_concrete', base_material='stone_bricks', roof_material='deepslate_tiles',
        roofs=[], walls=[{'wall': 1, 'material': 'white_concrete',
                          'photo_corners_xy': np.rint(corners * 1000).astype(int).tolist()}], features=[
            feature('Gable', [(8, 14, 15), (10, 16, 15), (12, 14, 15), (12, 11, 15), (8, 11, 15)]),
            feature('Narrow', [(4, 8, 15), (6, 8, 15), (6, 3, 15), (4, 3, 15)]),
            feature('Disconnected', [(4, 19, 15), (6, 19, 15), (6, 17, 15), (4, 17, 15)]),
        ],
    )
    layout.features[1].clay_outline_xy = None
    colors, report = paint_projected_windows(occupied, grid, before, {1: wall}, layout)

    assert [window['name'] for window in report['applied']] == ['Gable', 'Narrow']
    assert [window['method'] for window in report['applied']] == ['clay_outline', 'photo_projection']
    assert [window['name'] for window in report['skipped']] == ['Disconnected']
    assert (colors[:, 11:16, 14] == 'glass').any()
    assert (colors[4:6, 4:7, 14] == 'glass').any()
    assert (colors[4:6, 3, 14] == 'black_concrete').any()
    assert (colors[4:7, 17:, 14] == 'white_concrete').all()
    np.testing.assert_array_equal(colors[~occupied], before[~occupied])
    solid, simple = paint_projected_windows(occupied, grid, before, {1: wall}, layout, solid_glass=True)
    assert {entry['frame_blocks'] for entry in simple['applied']} == {0}
    assert set(solid[occupied]) == {'white_concrete', 'glass'}


def test_unmatched_projected_window_keeps_texture_on_existing_wall_cells():
    np = pytest.importorskip('numpy')
    from photo2craft.clay import RESOLUTION, clay_yaw, project
    from photo2craft.mesh import BlockGrid
    from photo2craft.photo_layout import ProjectedPhotoLayout, paint_projected_windows
    from photo2craft.windows import Wall

    shape = (20, 20, 20)
    grid = BlockGrid(np.diag([1, 1, -1]), np.full(3, -.5), 20, np.array(shape))
    occupied = np.zeros(shape, dtype=bool)
    occupied[2:18, 2:16, 14] = True
    original = occupied.copy()
    original[12, 7, 14] = False
    before = np.full(shape, 'white_concrete', dtype='<U19')
    before[12, 8, 14] = 'deepslate_tiles'
    texture = np.full(shape, 'stone_bricks', dtype='<U19')

    def screen(points):
        return project(grid.world_points(np.asarray(points)), clay_yaw(0)) / (RESOLUTION - 1)

    def feature(name, left, right, bottom, top):
        outline = screen([(right, top, 15), (left, top, 15), (left, bottom, 15), (right, bottom, 15)])
        polygon = np.rint(outline * 1000).astype(int).tolist()
        return {'id': name, 'wall': 1, 'view': 0, 'photo_outline_xy': polygon,
                'clay_outline_xy': polygon, 'trim_color': None}

    corners = screen([(8, 14, 15), (2, 14, 15), (2, 3, 15), (8, 3, 15)])
    wall = Wall(0, 2, 1, 14, corners, (2, 8, 3, 14))
    layout = ProjectedPhotoLayout(wall_material='white_concrete', base_material='gray_concrete',
                                  roof_material='deepslate_tiles', roofs=[], walls=[], features=[
        feature('Confirmed', 3, 7, 5, 9),
        feature('Small wall patch', 11, 15, 6, 10),
        feature('Mostly outside', 8, 12, 15, 20),
    ])
    colors, report = paint_projected_windows(occupied, grid, before, {1: wall}, layout,
                                             solid_glass=True, original=original, texture=texture)

    assert report['wall_matches'] == 1
    assert [item['name'] for item in report['applied']] == ['Confirmed']
    skipped = {item['name']: item for item in report['skipped']}
    assert skipped['Small wall patch']['preserved_texture_blocks'] > 0
    assert 'preserved_texture_blocks' not in skipped['Mostly outside']
    assert colors[5, 7, 14] == 'glass'
    assert colors[13, 7, 14] == 'stone_bricks'
    assert colors[12, 7, 14] == 'white_concrete'
    assert colors[12, 8, 14] == 'deepslate_tiles'
    np.testing.assert_array_equal(colors[~occupied], before[~occupied])


def test_disputed_clay_opening_prefers_agreement_and_is_order_independent():
    np = pytest.importorskip('numpy')
    from photo2craft.photo_layout import ProjectedPlacement, ProjectedWindow, disputed_placements

    def outline(x, y):
        return [(x - 10, y - 24), (x + 10, y - 24), (x + 10, y + 24), (x - 10, y + 24)]

    def placement(label, photo, clay, column):
        window = ProjectedWindow(id=label, wall=1, view=0, photo_outline_xy=outline(*photo),
                                 clay_outline_xy=outline(*clay), trim_color=None)
        return ProjectedPlacement(window, 1, np.asarray(outline(*clay)) / 1000,
                                  np.array([[column, 0, 2]]), np.array([True]), 'clay_outline')

    locations = [(300, 420), (420, 420), (540, 420), (300, 580), (420, 580), (540, 580)]
    good = [placement(f'F{i}', (x, y), (x // 2 + 200, y // 2 + 300), i)
            for i, (x, y) in enumerate(locations)]
    stray = placement('Tower', (140, 470), (410, 510), 1)
    for candidates in ([stray, *good], [*good[::-1], stray]):
        assert {candidates[index].window.id for index in disputed_placements(candidates)} == {'Tower'}
    assert disputed_placements([stray, good[1]]) == {0, 1}


def test_clay_extent_can_only_expand_to_a_single_overlapping_recess():
    np = pytest.importorskip('numpy')
    from photo2craft.clay import RESOLUTION
    from photo2craft.windows import extend_to_recess

    outline = np.array([(104, 103), (112, 103), (112, 119), (104, 119)]) / (RESOLUTION - 1)
    opening = np.zeros((RESOLUTION, RESOLUTION), dtype=bool)
    opening[100:125, 100:118] = True
    neighbor = np.roll(opening, 24, axis=1)
    ambiguous = np.roll(opening, 3, axis=1)

    assert extend_to_recess(outline, [opening, neighbor]) is opening
    assert extend_to_recess(outline, [opening, ambiguous]) is None
    assert extend_to_recess(outline, [neighbor]) is None
