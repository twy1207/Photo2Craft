from types import SimpleNamespace

import pytest


def test_reviewed_wall_at_a_smaller_grid_excludes_a_canopy_inside_its_outline():
    np = pytest.importorskip('numpy')
    from PIL import Image
    from photo2craft.orthographic import CELL_PIXELS
    from photo2craft.wall_material_review import WallRegion, reviewed_wall_patch

    occupied = np.zeros((12, 9, 10), dtype=bool)
    occupied[:, :, 5] = True
    occupied[:, 3, 7] = True
    back = np.full(occupied.shape[:2], 5.4)
    back[:, 3] = 7.4
    colors = np.full(occupied.shape, 'black_concrete')
    reference = WallRegion(direction='back', depth=10.8,
                           outline_xy=[[167, 333], [833, 333], [833, 667], [167, 667]])
    plan = SimpleNamespace(size=(24, 18, 20), extent=32)
    texture = Image.new('RGB', (12 * CELL_PIXELS, 9 * CELL_PIXELS), (45, 25, 25))

    cells, _ = reviewed_wall_patch(reference, plan, 16, occupied, occupied, {2: (back, back)}, colors,
                                  {'back': texture}, np.zeros_like(occupied))

    assert len(cells) == 16
    assert (cells[:, 2] == 5).all()
