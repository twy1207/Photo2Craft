import pytest


def depth_from_voxels(np, occupied):
    depths = {}
    for axis in range(3):
        columns = np.moveaxis(occupied, axis, -1)
        hits = columns.any(axis=-1)
        depths[axis] = (
            np.where(hits, columns.argmax(axis=-1), np.inf),
            np.where(hits, columns.shape[-1] - columns[..., ::-1].argmax(axis=-1), -np.inf),
        )
    return depths


def test_through_opening_stays_empty_even_if_a_window_is_proposed():
    np = pytest.importorskip('numpy')
    from photo2craft.clay import RESOLUTION, raster_mask
    from photo2craft.feature_review import FacadeFeature, through_apertures, verify_facade_features
    from photo2craft.refine import SurfaceRegion, apply_regions

    draft = np.zeros((12, 12, 6), dtype=bool)
    draft[1:11, 1:11, 2:4] = True
    draft[4:8, 4:8, :] = False
    depths = depth_from_voxels(np, draft)
    apertures = through_apertures(draft, depths)
    assert [(item.axis, len(item.columns)) for item in apertures] == [(2, 16)]
    outline = [(380, 380), (620, 380), (620, 620), (380, 620)]
    pixels = raster_mask([np.asarray(outline) * (RESOLUTION - 1) / 1000])
    proposals = [
        FacadeFeature(id=label, kind=kind, wall=None, view=0, photo_outline_xy=outline, clay_outline_xy=outline)
        for label, kind in [('Passage', 'opening'), ('Misread', 'window')]
    ]
    windows, openings, skipped, _, air = verify_facade_features(
        proposals, apertures, {0: {1: pixels}}, {}, None, draft, depths)

    assert windows == []
    assert [item['method'] for item in openings] == ['through_mesh']
    assert [item['reason'] for item in skipped] == ['window_overlaps_through_opening']
    filler = SurfaceRegion('roof', 1, 1, np.array([[4, 8, 2]]),
                           np.array([[4, 7, 2]]), np.empty((0, 3), dtype=int))
    corrected, report = apply_regions(draft, depths, [filler], {1}, protected_air=air)
    np.testing.assert_array_equal(corrected, draft)
    assert report['skipped'] == [{'region': 1, 'reason': 'protected_opening'}]


def test_open_entrance_has_room_behind_mouth_even_with_a_rear_wall():
    np = pytest.importorskip('numpy')
    from photo2craft.clay import clay_yaw, project, raster_mask
    from photo2craft.feature_review import measured_entrance
    from photo2craft.mesh import BlockGrid
    from photo2craft.windows import Wall

    shape = (16, 16, 16)
    grid = BlockGrid(np.diag([1, 1, -1]), np.full(3, -.5), 16, np.array(shape))
    draft = np.zeros(shape, dtype=bool)
    draft[2:14, 2:12, 10] = True
    draft[2:14, 2:12, 6] = True
    draft[6:10, 2:8, 10] = False
    outlines = np.array([(6, 2, 11), (10, 2, 11), (10, 8, 11), (6, 8, 11)])
    pixels = raster_mask([project(grid.world_points(outlines), clay_yaw(0))])
    wall = Wall(0, 2, 1, 10, np.empty((4, 2)), (2, 14, 2, 12))

    opening = measured_entrance(pixels, wall, grid, draft, depth_from_voxels(np, draft))
    assert len(opening) == 4 * 6 * 3
    assert set(opening[:, 2]) == {8, 9, 10}
    assert not draft[tuple(opening.T)].any()
    draft[6:10, 2:8, 9] = True
    assert measured_entrance(pixels, wall, grid, draft, depth_from_voxels(np, draft)) is None


def test_separate_source_windows_keep_an_existing_wall_column():
    np = pytest.importorskip('numpy')
    from photo2craft.feature_review import FacadeRow, separate_window_rows
    from photo2craft.photo_layout import ProjectedPlacement, ProjectedWindow
    from photo2craft.windows import Wall

    def patch(name, x, columns):
        outline = [(x, 100), (x + 100, 100), (x + 100, 350), (x, 350)]
        window = ProjectedWindow(id=name, wall=1, view=0, photo_outline_xy=outline,
                                 clay_outline_xy=outline, trim_color=None)
        cells = np.array([(column, y, 0) for column in columns for y in (2, 3, 4)])
        return ProjectedPlacement(window, 1, np.array(outline), cells, np.ones(len(cells), bool), 'clay_outline')

    first, second = patch('left', 120, range(2, 6)), patch('right', 260, range(5, 9))
    row = FacadeRow(wall=1, count=2, ordered_ids=['left', 'right'])
    wall = Wall(0, 2, 0, 0, np.empty((4, 2)))
    kept, reports, rejected = separate_window_rows([first, second], [row], {1: wall})
    assert not rejected
    assert reports[0]['separators'][0]['column'] == 5
    assert set(kept[0].cells[:, 0]) == {2, 3, 4}
    assert set(kept[1].cells[:, 0]) == {6, 7, 8}
