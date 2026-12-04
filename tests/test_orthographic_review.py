import pytest


def rectangular_wall():
    np = pytest.importorskip('numpy')
    occupied = np.zeros((10, 8, 4), dtype=bool)
    occupied[:, :, 0] = True
    materials = np.full(occupied.shape, 'white_concrete', dtype='<U19')
    corners = [(0, 0), (1000, 0), (1000, 1000), (0, 1000)]
    return occupied, materials, dict(
        facade='main', direction='front', depth=0, photo_points=corners, view_points=corners,
    )


def source_window():
    from photo2craft.orthographic_review import PhotoFeature

    return PhotoFeature(kind='window', facade='main', shape='rectangle',
                        photo_outline_xy=[(200, 250), (400, 250), (400, 625), (200, 625)])


def test_photo_window_paints_a_flat_orthographic_wall():
    from photo2craft.orthographic_review import Matches, paint_features

    occupied, materials, match = rectangular_wall()
    colors, [placed] = paint_features(occupied, materials, {'F1': source_window()},
                                      Matches(walls=[match]))
    assert placed['status'] == 'applied'
    assert sorted(placed['cells']) == [[x, y, 0] for x in (2, 3) for y in (3, 4, 5)]
    assert int((colors == 'glass').sum()) == 6
    assert occupied[:, :, 0].all()
    assert (materials == 'white_concrete').all()


def test_photo_labels_accept_equivalent_provider_terms():
    from photo2craft.orthographic_review import PhotoFeature

    feature = PhotoFeature.model_validate({**source_window().model_dump(),
                                           'kind': 'posts', 'shape': 'rectangular'})
    assert (feature.kind, feature.shape) == ('post', 'rectangle')


def test_wall_behind_a_visible_facade_is_excluded():
    from photo2craft.orthographic import FACES
    from photo2craft.orthographic_review import Matches, paint_features

    occupied, materials, match = rectangular_wall()
    occupied[:, :, 3] = True
    assert [candidate['depth'] for candidate in FACES['front'].wall_candidates(occupied)] == [0]

    colors, [held] = paint_features(occupied, materials, {'F1': source_window()},
                                    Matches(walls=[{**match, 'depth': 3}]))
    assert held['reason'] == 'wall_hidden_in_reference'
    assert (colors == materials).all()


def wall_atlas_scene():
    np = pytest.importorskip('numpy')
    from photo2craft.surfaces import exposed_levels
    from photo2craft.wall_atlas import detect_walls

    occupied = np.zeros((20, 8, 5), dtype=bool)
    occupied[1:8, :, 2] = True
    occupied[12:19, :, 2] = True
    depths = {}
    for axis in range(3):
        levels = [exposed_levels(occupied, axis, side) for side in (0, 1)]
        depths[axis] = tuple(np.where(layer >= 0, layer + .5, missing)
                             for layer, missing in zip(levels, (np.inf, -np.inf)))
    walls = detect_walls(occupied, depths)
    return occupied, walls


def test_separate_walls_at_the_same_depth_keep_distinct_ids_across_views():
    from photo2craft.wall_atlas import view_wall_labels

    occupied, walls = wall_atlas_scene()
    front = view_wall_labels(occupied, walls, 'front')
    top = view_wall_labels(occupied, walls, 'top')
    left, right = front[2, 4], front[2, 15]
    assert left > 0 and right > 0 and left != right
    assert front[2, 10] == 0
    assert list(top[2, [4, 15]]) == [left, right]


def test_photo_wall_overlay_holds_two_equally_supported_patches(tmp_path):
    import json

    from PIL import Image

    from photo2craft.orthographic_review import Matches, write_photo_wall_overlay

    occupied, walls = wall_atlas_scene()
    corners = [(0, 0), (1000, 0), (1000, 1000), (0, 1000)]
    matches = Matches(walls=[dict(facade='main', direction='front', depth=2,
                                  photo_points=corners, view_points=corners)])
    source = tmp_path / 'photo.png'
    Image.new('RGB', (100, 80), 'white').save(source)
    write_photo_wall_overlay(tmp_path, source, walls, matches, occupied, 'replay')
    [record] = json.loads((tmp_path / 'photo-walls.json').read_text(encoding='utf-8'))['facades']
    assert record['status'] == 'held'
    assert record['reason'] == 'ambiguous_wall_overlap'


def test_bad_independent_landmark_and_conflicting_windows_are_held():
    from photo2craft.orthographic_review import Matches, paint_features

    occupied, materials, match = rectangular_wall()
    mismatch = {**match, 'photo_check': (500, 500), 'view_check': (875, 875)}
    colors, [held] = paint_features(occupied, materials, {'F1': source_window()},
                                    Matches(walls=[mismatch]))
    assert held['reason'] == 'check_landmark_disagrees'
    assert not (colors == 'glass').any()

    colors, results = paint_features(occupied, materials, {'F1': source_window(), 'F2': source_window()},
                                     Matches(walls=[match]))
    assert [result['reason'] for result in results] == ['overlapping_feature', 'overlapping_feature']
    assert not (colors == 'glass').any()
