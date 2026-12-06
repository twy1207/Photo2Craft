import pytest


def test_hollow_interior_keeps_the_shell_aperture_and_locked_cells():
    np = pytest.importorskip('numpy')
    from photo2craft.surfaces import exposed_levels, hollow_interior
    from photo2craft.topology import keeps_connections

    draft = np.zeros((11, 9, 10), dtype=bool)
    draft[2:9, 1:8, 1:9] = True
    draft[4:6, 2:5, 1:9] = False
    depths = {axis: (exposed_levels(draft, axis, 0) + .1, exposed_levels(draft, axis, 1) + .9)
              for axis in range(3)}
    locked = np.zeros_like(draft)
    locked[7, 5, 4] = True

    hollow = hollow_interior(draft, depths, locked)

    assert not hollow[7, 5, 5]
    assert hollow[7, 5, 4]
    assert not hollow[4:6, 2:5, 1:9].any()
    assert keeps_connections(draft, hollow, allow_discard=True)
    for axis in range(3):
        for side in (0, 1):
            np.testing.assert_array_equal(exposed_levels(hollow, axis, side), exposed_levels(draft, axis, side))


def test_reviewed_roof_correction_smooths_the_plane_without_crossing_a_step():
    np = pytest.importorskip('numpy')
    from photo2craft.refine import apply_regions, surface_regions

    shape = (25, 27, 24)
    x, _ = np.indices((25, 24))
    depth = 8.25 + .5 * x + 3 * (x >= 15)
    levels = np.floor(depth + .25).astype(int)
    levels[8, 10] += 1
    original = np.arange(shape[1])[None, :, None] <= levels[:, None, :]
    depths = {axis: [np.full(tuple(size for i, size in enumerate(shape) if i != axis), np.inf)
                     for _ in range(2)] for axis in range(3)}
    depths[1][1] = depth
    regions = surface_regions(original, depths)
    assert len(regions) == 1 and regions[0].kind == 'roof'

    preserved, _ = apply_regions(original, depths, regions, set())
    np.testing.assert_array_equal(preserved, original)
    corrected, report = apply_regions(original, depths, regions, {1})
    expected = original.copy()
    expected[8, 13, 10] = False
    np.testing.assert_array_equal(corrected, expected)
    assert len(report['applied']) == 1


def test_neutral_texture_colors_match_across_the_signed_lab_boundary():
    np = pytest.importorskip('numpy')
    from photo2craft.textures import match_colors

    close_grays = np.array([[150, 150, 150], [150, 149, 150], [150, 151, 150]], dtype=np.uint8)
    assert match_colors(close_grays).tolist() == ['stone_bricks'] * 3


def test_roof_interpolation_keeps_the_edge_between_planes():
    np = pytest.importorskip("numpy")
    from photo2craft.surfaces import plane_targets

    x = np.indices((20, 15))[0]
    depth = 7.2 + .5 * x
    depth[6, 7] += .9
    depth[11:] += 3
    centers, levels = plane_targets(depth, 1, 1, np.array([20, 23, 15]))
    targets = dict(zip(map(tuple, centers.tolist()), levels.tolist()))

    assert targets[(6, 7)] == 10
    assert targets[(15, 7)] == 17
    assert (10, 7) not in targets and (11, 7) not in targets


def test_joined_roof_plane_smooths_a_broad_bump_and_preserves_a_step():
    np = pytest.importorskip("numpy")
    from photo2craft.surfaces import align_boundary

    shape = np.array([27, 32, 26])
    x, z = np.indices((27, 26))
    plane = 7.2 + .5 * x + .22 * z
    smooth_bump = 1.4 * np.exp(-((x - 13) ** 2 + (z - 12) ** 2) / 3.5)
    step = 1.5 * ((abs(x - 13) < 2) & (abs(z - 12) < 2))
    levels = np.arange(shape[1])[None, :, None]

    smooth_result = plane + smooth_bump
    occupied = levels <= np.floor(smooth_result[:, None, :] + .36)
    assert np.flatnonzero(occupied[13, :, 12])[-1] == 18
    align_boundary(occupied, smooth_result, 1, 1, shape)
    assert np.flatnonzero(occupied[13, :, 12])[-1] == 16

    stepped_result = plane + step
    occupied = levels <= np.floor(stepped_result[:, None, :] + .36)
    align_boundary(occupied, stepped_result, 1, 1, shape)
    assert np.flatnonzero(occupied[13, :, 12])[-1] == 18


def test_wall_footing_fills_a_short_gap_and_keeps_a_raised_slab():
    np = pytest.importorskip("numpy")
    from photo2craft.surfaces import fill_wall_footings

    occupied = np.zeros((18, 14, 22), dtype=bool)
    occupied[3:12, 1:10, 2:19] = True
    occupied[11, 1:3, 9:12] = False
    occupied[3:12, 1:3, 15:19] = False
    depth = np.where(occupied.any(axis=1), occupied.argmax(axis=1) + .2, np.inf)

    result = fill_wall_footings(occupied, depth)

    expected = occupied.copy()
    expected[11, 1:3, 9:12] = True
    np.testing.assert_array_equal(result, expected)


def test_sloping_wall_footing_uses_the_shared_base_and_preserves_an_opening():
    np = pytest.importorskip('numpy')
    from photo2craft.surfaces import exposed_levels, fill_wall_footings

    occupied = np.zeros((20, 12, 20), dtype=bool)
    for index in range(1, 19):
        base = (index - 1) // 6 + 1
        occupied[index, base:9, 1] = True
        occupied[1, base:9, index] = True
    occupied[3:20, :9, 19] = True
    occupied[19, :9, 3:20] = True
    occupied[2:4, 3:9, 18] = True
    occupied[18, 3:9, 2:4] = True
    excluded = np.zeros_like(occupied)
    excluded[15, :3, 1] = True
    depth = np.where(occupied.any(axis=1), occupied.argmax(axis=1) + .2, np.inf)

    result = fill_wall_footings(occupied, depth, excluded=excluded)
    bottom = exposed_levels(result, 1, 0)

    assert bottom[16, 1] == bottom[1, 16] == 0
    assert bottom[15, 1] == 3
    assert not result[7:14, :, 7:14].any()


def test_surface_alignment_respects_a_block_already_removed_by_clay():
    np = pytest.importorskip("numpy")
    from photo2craft.surfaces import align_boundary

    shape = np.array([15, 15, 15])
    occupied = np.zeros(shape, dtype=bool)
    occupied[:, :8, :] = True
    depth = np.full((15, 15), 8.4)
    excluded = np.zeros_like(occupied)
    excluded[7, 8, 7] = True

    align_boundary(occupied, depth, 1, 1, shape, excluded=excluded)

    assert occupied[7, 8, 6]
    assert not occupied[7, 8, 7]
    assert occupied[7, 7, 7]


def test_equal_roof_steps_are_protected_from_clay_misses():
    np = pytest.importorskip("numpy")
    from photo2craft.surfaces import protect_even_faces

    occupied = np.zeros((3, 7, 3), dtype=bool)
    occupied[:2, 4, 1] = True
    occupied[2, 5, 1] = True
    low = np.full((3, 3), np.inf)
    high = np.full((3, 3), -np.inf)
    high[:, 1] = 4.2

    protected = protect_even_faces(occupied, {1: (low, high)})

    assert protected[:2, 4, 1].all()
    assert not protected[2, 5, 1]


def test_wall_plane_uses_the_vertical_axis_of_the_projection():
    np = pytest.importorskip("numpy")
    from photo2craft.surfaces import plane_targets

    y, z = np.indices((20, 20))
    shape = np.array([20, 20, 20])

    centers, _ = plane_targets(7.2 + .45 * z, 0, 1, shape)
    assert [8, 7] in centers.tolist()
    centers, _ = plane_targets(7.2 + .45 * y, 0, 1, shape)
    assert not len(centers)


def test_footing_bridges_one_layer_without_extending_a_two_layer_step():
    np = pytest.importorskip("numpy")
    from photo2craft.surfaces import bridge_footing_profile

    profile = np.array([0, 0, 0, 1, 1, 1, 0, 0, 0, 1, 1])
    np.testing.assert_array_equal(bridge_footing_profile(profile), np.zeros_like(profile))
    profile = np.array([0, 0, 0, 2, 2, 2, 0, 0, 0, 2, 2])
    np.testing.assert_array_equal(bridge_footing_profile(profile), profile)


def test_clay_trim_removes_tips_and_detached_noise_without_cutting_a_link():
    np = pytest.importorskip("numpy")
    from photo2craft.topology import keeps_connections, trim_connected

    occupied = np.zeros((7, 5, 5), dtype=bool)
    occupied[1:6, 2, 2] = True
    occupied[1, 0, :2] = True
    outside = np.array([[3, 2, 2], [5, 2, 2], [1, 0, 0], [1, 0, 1]])

    result = trim_connected(occupied, outside)

    assert result[3, 2, 2]
    assert not result[5, 2, 2]
    assert not result[1, 0, :2].any()
    assert keeps_connections(occupied, result, allow_discard=True)
