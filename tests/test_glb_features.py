from unittest.mock import patch

import pytest


@pytest.mark.parametrize(('setback', 'transparent', 'status', 'method'), [
    (.36, True, 'applied', 'recessed'),
    (.10, True, 'applied', 'surface'),
    (.36, False, 'applied', 'recessed'),
    (0., False, 'held', None),
])
def test_window_evidence_and_safe_placement_are_separate(setback, transparent, status, method):
    np = pytest.importorskip('numpy')
    from PIL import Image
    from photo2craft.glb_features import apply_detected_features, inspect_facades
    from photo2craft.orthographic import BACKGROUND_RGB, CELL_PIXELS, FACES

    shape = (12, 12, 8)
    front = np.full(shape[:2], 3.2)
    front[4:7, 3:8] += setback
    side = np.full((12, 8), np.inf)
    side[:, 3] = .5
    depths = {0: (side, side), 2: (front, front)}
    occupied = np.zeros(shape, dtype=bool)
    occupied[:, :, 3] = True
    materials = np.full(shape, 'white_concrete', dtype='U21')
    texture = np.full((12 * CELL_PIXELS, 12 * CELL_PIXELS, 3), 196, dtype=np.uint8)
    region = np.s_[4*CELL_PIXELS:9*CELL_PIXELS, 4*CELL_PIXELS:7*CELL_PIXELS]
    texture[region] = BACKGROUND_RGB if transparent else (91, 115, 138)
    opacity = np.ones(texture.shape[:2], dtype=bool)
    opacity[region] = not transparent

    def reference(model, positions, dimensions, face, *, include_opacity):
        assert include_opacity
        return (Image.fromarray(texture), opacity) if face is FACES['front'] else None

    with patch('photo2craft.glb_features.mesh_texture_image', side_effect=reference):
        candidates, _, textures = inspect_facades(None, None, occupied, depths)
    actual, colors = apply_detected_features(occupied, depths, occupied, materials, candidates, textures)

    [window] = candidates
    assert window['kind'] == 'window'
    assert window['status'] == status
    assert window.get('method', 'recessed' if status == 'applied' else None) == method
    assert np.count_nonzero(colors == 'glass') == (15 if status == 'applied' else 0)
    assert np.array_equal(actual, occupied) == (method != 'recessed')


def test_triangular_glazing_keeps_the_exact_mesh_pane_mask():
    np = pytest.importorskip('numpy')
    from photo2craft.glb_features import transparent_windows
    from photo2craft.glb_windows import GLBWindow, apply_glb_windows
    from photo2craft.orthographic import FACES

    shape = (14, 14, 8)
    face = FACES['front']
    visible = np.ones(shape[:2], dtype=bool)
    raw_depth = np.full(shape[:2], 3.2)
    occupied = np.zeros(shape, dtype=bool)
    occupied[:, :, 3] = True
    materials = np.full(shape, 'white_concrete', dtype='U21')
    pane = np.zeros_like(visible)
    for row in range(5):
        pane[3 + row, 8 - row:9] = True
    opacity = ~pane
    [candidate] = transparent_windows(opacity, 80 * opacity, face.screen(raw_depth), visible)
    inferred = np.zeros_like(visible)
    inferred[tuple(np.asarray(candidate.pane_cells).T)] = True
    window = GLBWindow(id='gable', direction='front', outline_xy=candidate.outline(visible.shape))

    front = (raw_depth, raw_depth)
    side = (np.full((14, 8), np.inf),) * 2
    actual, colors, [record] = apply_glb_windows(
        occupied, {0: side, 2: front}, materials, [window], surface_depths={'gable': 3.2},
        surface_masks={'gable': inferred},
    )

    assert record['glass_blocks'] == 15
    np.testing.assert_array_equal(actual, occupied)
    np.testing.assert_array_equal(face.screen(colors[:, :, 3] == 'glass'), pane)
