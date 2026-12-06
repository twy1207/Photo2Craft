import pytest


def arcade(*, lean=0, cap=False, skew=0):
    np = pytest.importorskip('numpy')
    trimesh = pytest.importorskip('trimesh')
    from photo2craft.mesh import voxelize

    def box(size, center):
        return trimesh.creation.box(size).apply_translation(center)

    parts = [box((20, .8, 5), (10.5, 1.4, 5)), box((20, .8, 5), (10.5, 9.5, 5))]
    for index, x in enumerate((4.9, 10.9, 16.9)):
        shaft = box((.7, 7.6, .7), (x, 5.45, 4.9 + index * skew))
        shaft.vertices[:, 2] += lean * (shaft.vertices[:, 1] - 1.65) / 7.6
        parts.append(shaft)
    if cap:
        parts.append(box((1.35, .75, 1.35), (4.9, 2.45, 4.9)))
    mesh = trimesh.util.concatenate(parts)
    points, faces = np.asarray(mesh.vertices), np.asarray(mesh.faces)
    return voxelize(points, faces, np.array([22, 11, 11])), points, faces


def test_repeated_posts_thin_to_one_block_and_keep_caps_glass_and_attachments():
    np = pytest.importorskip('numpy')
    from photo2craft.posts import straighten_posts

    draft, points, faces = arcade(cap=True)
    glass = np.zeros_like(draft)
    glass[17, 5, 5] = True
    assert draft[17, 5, 5]
    result, report = straighten_posts(draft, draft, points, faces, protected=glass)

    assert len(report['applied']) == 2
    assert result[4, 1:10, 4].all() and result[10, 1:10, 4].all()
    assert result[3:6, 3:9, 3:6].sum() == 6
    assert result[9:12, 2:9, 3:6].sum() == 7
    np.testing.assert_array_equal(result[:6, 2, :], draft[:6, 2, :])
    np.testing.assert_array_equal(result[15:], draft[15:])
    np.testing.assert_array_equal(result[:, [1, 9], :], draft[:, [1, 9], :])


@pytest.mark.parametrize('lean', [.75, 1.3])
def test_repeated_steep_diagonals_remain_diagonal(lean):
    np = pytest.importorskip('numpy')
    from photo2craft.posts import straighten_posts

    draft, points, faces = arcade(lean=lean)
    result, report = straighten_posts(draft, draft, points, faces)
    assert not report['applied']
    np.testing.assert_array_equal(result, draft)


def test_row_can_run_across_the_grid_at_an_angle():
    from photo2craft.posts import straighten_posts

    draft, points, faces = arcade(skew=1)
    _, report = straighten_posts(draft, draft, points, faces)
    assert [post['column'] for post in report['applied']] == [[4, 4], [10, 5], [16, 6]]


def test_post_material_is_unified_only_on_the_measured_shaft():
    np = pytest.importorskip('numpy')
    from photo2craft.part_materials import paint_posts
    from photo2craft.posts import measured_posts

    draft, points, faces = arcade(cap=True)
    colors = np.full(draft.shape, 'white_concrete', dtype='U22')
    colors[4, 4, 4] = 'light_gray_concrete'
    colors[4, 2, 4] = 'stone_bricks'
    indices = np.flatnonzero(draft)
    rgb = np.full((len(indices), 3), 198, dtype=np.uint8)
    mask = np.zeros_like(draft)

    posts = list(measured_posts(draft, points, faces))
    changed = paint_posts(posts, [], draft, (indices, rgb), colors, mask)

    assert changed == 1
    assert colors[4, 4, 4] == 'white_concrete'
    assert colors[4, 2, 4] == 'stone_bricks'


def test_matching_post_row_shares_color_from_the_shaft_centers():
    np = pytest.importorskip('numpy')
    from PIL import Image
    from photo2craft.orthographic import CELL_PIXELS
    from photo2craft.part_materials import paint_posts
    from photo2craft.posts import measured_posts, repeated_post_rows, thin_post_rows

    draft, points, faces = arcade(cap=True)
    posts = list(measured_posts(draft, points, faces))
    rows = repeated_post_rows(posts)
    occupied, report = thin_post_rows(draft, rows)
    assert len(report['applied']) == 3

    colors = np.full(draft.shape, 'stone_bricks', dtype='U22')
    indices = np.flatnonzero(draft)
    sampled = indices, np.full((len(indices), 3), 138, dtype=np.uint8)
    image = Image.new('RGB', (draft.shape[0] * CELL_PIXELS, draft.shape[1] * CELL_PIXELS), (233, 233, 233))
    projections = {'front': (image, np.ones((image.height, image.width), dtype=bool))}
    protected = np.zeros_like(draft)

    paint_posts(posts, rows, occupied, sampled, colors, protected, projections=projections)

    for post in posts:
        x, z = post.column
        assert (colors[x, 3:9, z] == 'white_concrete').all()
    assert colors[4, 2, 4] == 'stone_bricks'
