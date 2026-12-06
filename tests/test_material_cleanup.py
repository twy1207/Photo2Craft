import pytest


def test_spot_cleanup_strength_preserves_openings_and_color_boundaries():
    np = pytest.importorskip('numpy')
    from photo2craft.spot_cleanup import plane_spots

    shape = (21, 30)
    material = np.zeros(shape, dtype=int)
    depth = np.full(shape, 4.2)
    colors = np.broadcast_to([70., 2., 4.], (*shape, 3)).copy()
    valid = np.ones(shape, dtype=bool)
    locked = np.zeros(shape, dtype=bool)

    for feature, points in enumerate((np.s_[3:5, 3:5], np.s_[3:6, 9:12], np.s_[8:13, 3:8],
                                      np.s_[9:12, 11:13], np.s_[4:7, 17:20], np.s_[9:12, 17:20]), 1):
        material[points] = feature
        colors[points][:, :, 0] -= 8
    locked[9:12, 11:13] = True
    colors[4:7, 17:20, 1] += 30
    depth[9:12, 17:20] += 1.2

    result = {level: set() for level in ('light', 'normal', 'strong')}
    for level, coordinates, target in plane_spots(material, depth, colors, valid, locked, None):
        assert target == 0
        result[level].update(set(material[coordinates]))

    assert result == {'light': {1}, 'normal': {1, 2}, 'strong': {1, 2, 3}}


def test_surface_material_cleanup_merges_shading_and_preserves_a_door():
    np = pytest.importorskip('numpy')
    from photo2craft.material_cleanup import clean_texture

    shape = (24, 16, 10)
    occupied = np.zeros(shape, dtype=bool)
    occupied[:, :, 3] = True
    points = np.argwhere(occupied)
    shade = np.rint(155 + 65 * (points[:, 0] / 23)).astype(np.uint8)
    rgb = np.repeat(shade[:, None], 3, axis=1)
    door = ((points[:, 0] >= 10) & (points[:, 0] < 14) & (points[:, 1] < 8))
    rgb[door] = [52, 73, 91]
    depths = {axis: [np.full(tuple(n for i, n in enumerate(shape) if i != axis), np.inf) for _ in range(2)]
              for axis in range(3)}
    depths[2][0].fill(3.2)
    indices = np.ravel_multi_index(points.T, shape)

    original, cleaned, report = clean_texture(occupied, depths, (indices, rgb))

    assert len(set(original.flat[indices[~door]])) > 1
    assert len(set(cleaned.flat[indices[~door]])) == 1
    np.testing.assert_array_equal(cleaned.flat[indices[door]], original.flat[indices[door]])
    assert cleaned.flat[indices[door][0]] != cleaned.flat[indices[~door][0]]
    assert report['walls'] > 0


@pytest.mark.parametrize(('rgb', 'material'), [((108, 72, 68), 'bricks'), ((47, 34, 34), 'bricks'),
                                               ((28, 28, 28), 'black_concrete'), ((88, 67, 45), 'dark_oak_planks')])
def test_wall_cleanup_preserves_the_red_hue_of_shaded_bricks(rgb, material):
    np = pytest.importorskip('numpy')
    from photo2craft.material_cleanup import normalize_plane
    from photo2craft.textures import lab_colors

    palette, colors = lab_colors(np.tile(np.uint8(rgb), (36, 1)))
    depth = np.full((6, 6), 3.2)
    eligible = np.ones(depth.shape, dtype=bool)

    [(cells, picked)] = normalize_plane(colors.reshape(6, 6, 3), depth, eligible, palette, wall=True)

    assert len(cells) == eligible.sum()
    assert picked == material


def test_deep_shadow_joins_the_brick_surface_while_protected_door_keeps_its_color():
    np = pytest.importorskip('numpy')
    from photo2craft.material_cleanup import clean_texture

    shape = (18, 12, 8)
    occupied = np.zeros(shape, dtype=bool)
    occupied[:, :, 3] = True
    points = np.argwhere(occupied)
    shaded = points[:, 0] < 7
    door = (points[:, 0] >= 5) & (points[:, 0] < 9) & (points[:, 1] < 7)
    colors = np.tile(np.uint8([113, 76, 68]), (len(points), 1))
    colors[shaded] = [46, 31, 30]
    colors[door] = [26, 28, 30]
    protected = np.zeros_like(occupied)
    protected[tuple(points[door].T)] = True
    changed = np.ravel_multi_index(points.T, shape)
    front = np.full(shape[:2], 3.2)
    empty_side = np.full((12, 8), np.inf)
    empty_top = np.full((18, 8), np.inf)
    depths = {0: (empty_side, empty_side), 1: (empty_top, empty_top), 2: (front, front)}

    original, cleaned, _ = clean_texture(occupied, depths, (changed, colors), protected=protected)

    assert set(original.flat[changed[shaded & ~door]]) == {'black_concrete'}
    assert set(cleaned.flat[changed[~door]]) == {'bricks'}
    np.testing.assert_array_equal(cleaned.flat[changed[door]], original.flat[changed[door]])


def test_enclosed_shadow_merges_only_with_matching_wall_texture():
    np = pytest.importorskip('numpy')
    from PIL import Image
    from photo2craft.material_cleanup import normalize_plane, wall_texture_pattern
    from photo2craft.orthographic import CELL_PIXELS
    from photo2craft.textures import lab_colors

    shape = (12, 14)
    interior = np.s_[3:9, 4:10]
    shades = np.broadcast_to(np.uint8([113, 76, 68]), (*shape, 3)).copy()
    shades[interior] = [44, 33, 32]
    palette, colors = lab_colors(shades.reshape(-1, 3))
    colors = colors.reshape(*shape, 3)
    depth = np.full(shape, 5.2)
    eligible = np.ones(shape, dtype=bool)
    stripes = np.tile([.8, 1.2], CELL_PIXELS // 2)
    normal = np.tile(stripes[None, :], (CELL_PIXELS, 1))
    pattern = np.broadcast_to(normal, (*shape, *normal.shape)).copy()

    def material_at(pixels):
        gray = np.rint(shades.mean(axis=-1)[..., None, None] * pixels)
        image = Image.fromarray(gray.transpose(0, 2, 1, 3).reshape(np.array(shape) * CELL_PIXELS).astype(np.uint8))
        result = np.empty(shape, dtype=object)
        for cells, material in normalize_plane(colors, depth, eligible, palette, wall=True,
                                                texture_pattern=wall_texture_pattern(image, shape)):
            result[tuple(cells.T)] = material
        return set(result[interior].flat)

    assert material_at(pattern) == {'bricks'}
    pattern[interior] = normal.T
    assert material_at(pattern) == {'black_concrete'}


@pytest.mark.parametrize(('hue', 'expected'), [(4., 'bricks'), (1., 'black_concrete')])
def test_dark_grained_wall_uses_red_tint_to_recover_masonry(hue, expected):
    np = pytest.importorskip('numpy')
    from photo2craft.material_cleanup import normalize_plane
    from photo2craft.textures import lab_colors

    palette, _ = lab_colors(np.zeros((0, 3), dtype=np.uint8))
    colors = np.broadcast_to([13.3, hue, 0.], (6, 6, 3))
    patterns = np.broadcast_to([.04, .063], (6, 6, 2))
    depth = np.full((6, 6), 5.2)
    [(cells, material)] = normalize_plane(colors, depth, np.isfinite(depth), palette, wall=True,
                                          texture_pattern=patterns)

    assert len(cells) == 36
    assert material == expected


def test_shaded_wall_does_not_color_the_neutral_eaves():
    np = pytest.importorskip('numpy')
    from photo2craft.material_cleanup import normalize_plane
    from photo2craft.textures import lab_colors

    palette, _ = lab_colors(np.zeros((0, 3), dtype=np.uint8))
    colors = np.broadcast_to([13.3, 4., 0.], (8, 7, 3)).copy()
    colors[:2, :, 1] = 0
    patterns = np.broadcast_to([.04, .063], (8, 7, 2))
    depth = np.full((8, 7), 5.2)
    conversion = dict()
    for cells, picked in normalize_plane(colors, depth, np.isfinite(depth), palette, wall=True,
                                          texture_pattern=patterns):
        conversion.update((tuple(position), picked) for position in cells)

    assert {conversion[y, x] for y in range(2) for x in range(7)} == {'black_concrete'}
    assert {conversion[y, x] for y in range(2, 8) for x in range(7)} == {'bricks'}
