from unittest.mock import patch

import pytest


def test_roof_material_is_shared_across_an_evidenced_ridge():
    np = pytest.importorskip('numpy')
    from photo2craft.part_materials import MaterialPatch, paint_surface_parts

    colors = np.full((10, 11, 8), 'white_concrete', dtype='U22')
    protected = np.zeros_like(colors, dtype=bool)

    def roof(x, y, z, tone, material):
        cells = np.array([(i, y, k) for i in x for k in z])
        colors[tuple(cells.T)] = material
        chroma = np.tile(tone[1:], (len(cells), 1))
        return MaterialPatch('top', cells, np.array(tone), np.array([.04, .15]), material, 1., chroma)

    dark = roof(range(1, 5), 5, range(1, 5), (27, 0, -4), 'deepslate_tiles')
    lit = roof(range(5, 8), 6, range(1, 5), (45, 0, -4), 'gray_concrete')
    copper = roof(range(8, 10), 6, range(1, 5), (45, 21, 18), 'bricks')
    raised = roof(range(1, 5), 9, range(5, 7), (42, 0, -4), 'gray_concrete')
    colors[6, 6, 2] = 'glass'
    protected[6, 6, 2] = True

    assert paint_surface_parts([dark, lit, copper, raised], colors, protected, {}, roof=True) == 11
    assert colors[6, 6, 2] == 'glass'
    assert (colors[tuple(copper.cells.T)] == 'bricks').all()
    assert (colors[tuple(raised.cells.T)] == 'gray_concrete').all()


@pytest.mark.parametrize('eave', [False, True])
def test_wall_color_can_cross_a_foreground_eave_on_the_same_glb_plane(eave):
    np = pytest.importorskip('numpy')
    from photo2craft.part_materials import MaterialPatch, paint_surface_parts

    colors = np.full((8, 12, 10), 'black_concrete', dtype='U22')
    low = np.array([(4, y, z) for y in range(1, 4) for z in range(1, 8)])
    upper = low + (0, 6, 0)
    colors[tuple(low.T)] = 'stone_bricks'
    colors[tuple(upper.T)] = 'light_gray_concrete'
    patches = [MaterialPatch('right', cells, np.array([tone, 0, 3]), np.array([.02, .01]), material, support,
                             np.tile([0, 3], (len(cells), 1)))
               for cells, tone, material, support in [(low, 61, 'stone_bricks', .62),
                                                        (upper, 73, 'light_gray_concrete', .95)]]
    depth = np.full((12, 10), 4.2)
    if eave:
        depth[4:7, 1:8] = 7.2
    mask = np.zeros_like(colors, dtype=bool)

    changed = paint_surface_parts(patches, colors, mask, {0: (depth, depth)}, roof=False)

    assert changed == (len(low) if eave else 0)
    assert (colors[tuple(low.T)] == ('light_gray_concrete' if eave else 'stone_bricks')).all()
    assert (colors[7, 4:7, 1:8] == 'black_concrete').all()


def test_broad_color_band_is_detected_inside_a_planar_part():
    np = pytest.importorskip('numpy')
    from photo2craft.part_materials import contrasting_regions

    lab = np.full((8, 10, 3), [72, 0, 2], dtype=float)
    lab[:2] = [52, 0, 2]
    eligible = np.ones(lab.shape[:2], dtype=bool)

    separate = contrasting_regions(lab, eligible)

    assert separate[:2].all()
    assert not separate[2:].any()


def test_brick_color_requires_a_matching_tint_in_the_glb():
    np = pytest.importorskip('numpy')
    from photo2craft.part_materials import MaterialPatch, paint_surface_parts

    cells = np.array([(4, y, z) for y in range(2, 5) for z in range(2, 9)])
    colors = np.full((8, 10, 10), 'bricks', dtype='U22')
    colors[tuple(cells[:2].T)] = 'black_concrete'
    chroma = np.tile([10, 5], (len(cells), 1))
    chroma[0] = [0, -1]
    patch = MaterialPatch('right', cells, np.array([20, 10, 5]), np.array([.04, .05]), 'bricks', .9, chroma)

    assert paint_surface_parts([patch], colors, np.zeros_like(colors, dtype=bool), {}, roof=False) == 1
    assert colors[tuple(cells[0])] == 'black_concrete'
    assert colors[tuple(cells[1])] == 'bricks'


def test_roof_rim_extends_only_where_the_glb_plane_continues():
    np = pytest.importorskip('numpy')
    from PIL import Image
    from photo2craft.orthographic import CELL_PIXELS
    from photo2craft.part_materials import paint_surface_parts, surface_material_patches

    occupied = np.zeros((10, 12, 10), dtype=bool)
    occupied[2:7, 7, 3:7] = True
    occupied[7, 7, 4:6] = True
    occupied[7, 9, 6] = True
    depth = np.full((10, 10), -np.inf)
    depth[2:7, 3:7] = 7.3
    depth[7, 4:6] = 7.3
    depth[7, 6] = 9.3
    mask = np.zeros((10, 10), dtype=bool)
    mask[3:7, 2:7] = True
    colors = np.full(occupied.shape, 'gray_concrete', dtype='U22')
    colors[2:7, 7, 3:7] = 'deepslate_tiles'
    colors[7, 7, 5] = 'glass'
    protected = colors == 'glass'
    image = Image.new('RGB', (10 * CELL_PIXELS, 10 * CELL_PIXELS), (55, 60, 66))
    opacity = np.ones((image.height, image.width), dtype=bool)
    depths = {1: (depth, depth)}

    with patch('photo2craft.part_materials.visible_plane_patches', return_value=[(mask, None)]):
        patches = list(surface_material_patches(occupied, occupied, depths, colors, protected,
                                                {'top': (image, opacity)}, roof=True))
    changed = paint_surface_parts(patches, colors, protected, depths, roof=True)

    assert changed == 1
    assert colors[7, 7, 4] == 'deepslate_tiles'
    assert colors[7, 7, 5] == 'glass'
    assert colors[7, 9, 6] == 'gray_concrete'


def test_adjoining_orthogonal_walls_share_their_material_across_a_chamfer():
    np = pytest.importorskip('numpy')
    from photo2craft.part_materials import MaterialPatch, paint_surface_parts

    face = np.array([(x, y, 3) for x in range(2, 7) for y in range(3, 8)])
    side = np.array([(7, y, z) for z in range(4, 7) for y in range(3, 8)])
    colors = np.full((10, 10, 10), 'light_gray_concrete', dtype='U22')
    colors[tuple(face.T)] = 'white_concrete'
    patches = [MaterialPatch(name, cells, np.array([tone, 0, 2]), np.array([.02, .01]), material, .9,
                             np.tile([0, 2], (len(cells), 1)))
               for name, cells, tone, material in [('front', face, 77, 'white_concrete'),
                                                     ('right', side, 67, 'light_gray_concrete')]]

    changed = paint_surface_parts(patches, colors, np.zeros_like(colors, dtype=bool), {}, roof=False)

    assert changed == len(side)
    assert (colors[tuple(side.T)] == 'white_concrete').all()


def test_neutral_part_does_not_overwrite_a_colored_wall():
    np = pytest.importorskip('numpy')
    from photo2craft.part_materials import MaterialPatch, paint_surface_parts

    cells = np.array([(3, y, z) for y in range(3, 7) for z in range(3, 8)])
    colors = np.full((10, 10, 10), 'black_concrete', dtype='U22')
    colors[tuple(cells[0])] = 'bricks'
    colors[tuple(cells[1])] = 'deepslate_tiles'
    chroma = np.zeros((len(cells), 2))
    panel = MaterialPatch('right', cells, np.array([16, 0, 0]), np.array([.03, .02]), 'black_concrete', .9, chroma)

    changed = paint_surface_parts([panel], colors, np.zeros_like(colors, dtype=bool), {}, roof=False)

    assert changed == 1
    assert colors[tuple(cells[0])] == 'bricks'
    assert colors[tuple(cells[1])] == 'black_concrete'
