import pytest


def test_wall_homography_round_trips_a_grid_point():
    np = pytest.importorskip('numpy')
    from photo2craft.orthographic import FACES
    from photo2craft.wall_registration import Pose, camera_space
    from photo2craft.window_projection import wall_to_photo
    from photo2craft.windows import project_outline

    shape = np.array([30, 18, 21])
    face = FACES['back']
    depth = 18
    point = np.array([[21, 9, depth + .5]])
    alignment = {'yaw': 30, 'elevation': 12, 'camera_distance': 2., 'analysis_size_xy': [112, 84],
                 'projection_scale': 180., 'projection_offset_xy': [57., 39.]}
    pose = Pose(alignment['yaw'], alignment['elevation'], alignment['camera_distance'])
    camera, _, _ = camera_space((point - shape / 2) / max(shape), pose)
    photo = (camera * alignment['projection_scale'] + alignment['projection_offset_xy']) / [111, 83]
    rectified = project_outline(photo, np.linalg.inv(wall_to_photo(face, depth, shape, alignment)))
    assert rectified[0] == pytest.approx([.30, .50])


def test_projection_respects_openings_and_nearby_wall_ownership():
    np = pytest.importorskip('numpy')
    from photo2craft.orthographic_review import PhotoFeature
    from photo2craft.wall_atlas import WallPatch
    from photo2craft.window_projection import PHOTO_MASK_SIZE, WallProjection, paint_projected_windows

    occupied = np.ones((10, 10, 1), dtype=bool)
    materials = np.full(occupied.shape, 'white_concrete')
    allowed = np.ones((10, 10), dtype=bool)
    allowed[:, 7:] = False
    wall = WallPatch(1, 'front', np.argwhere(occupied), allowed)
    projection = WallProjection(wall, np.ones(PHOTO_MASK_SIZE[::-1], dtype=bool), np.eye(3), allowed,
                                np.zeros(allowed.shape, dtype=int), {})
    opening = [(100, 100), (300, 100), (300, 300), (100, 300)]
    windows = {
        'F1': PhotoFeature(kind='window', facade=None, photo_outline_xy=opening),
        'F2': PhotoFeature(kind='opening', facade=None, photo_outline_xy=opening),
        'F3': PhotoFeature(kind='window', facade=None,
                           photo_outline_xy=[(600, 400), (800, 400), (800, 700), (600, 700)]),
        'F4': PhotoFeature(kind='window', facade=None,
                           photo_outline_xy=[(300, 400), (500, 400), (500, 700), (300, 700)]),
    }
    colors, records = paint_projected_windows(occupied, materials, windows, {'main': projection})
    assert [row['status'] for row in records] == ['held', 'held', 'applied']
    assert records[0]['reason'] == 'overlapping_photo_opening'
    assert records[1]['reason'] == 'insufficient_wall_support'
    assert not (colors[7:] == 'glass').any()
    assert np.count_nonzero(colors == 'glass') == records[2]['glass_blocks']


def test_merge_only_panes_of_the_same_aligned_frame():
    pytest.importorskip('numpy')
    from photo2craft.window_projection import same_window_frame

    def frame(left, right, top=300, bottom=650):
        return {'view_outline_xy': [(left, top), (right, top), (right, bottom), (left, bottom)]}

    assert same_window_frame(frame(200, 299), frame(302, 399), (27, 35))
    assert not same_window_frame(frame(200, 299), frame(322, 420), (27, 35))
    assert not same_window_frame(frame(200, 299), frame(302, 399, top=330), (27, 35))
