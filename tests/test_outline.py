import pytest


def test_reviewed_corner_removes_outside_ledge_and_keeps_glass():
    np = pytest.importorskip('numpy')
    from photo2craft.outline import refine_outline
    from photo2craft.surfaces import exposed_levels

    draft = np.zeros((20, 16, 16), dtype=bool)
    draft[2:18, 2:13, 4:13] = True
    depths = {}
    for axis in range(3):
        depths[axis] = []
        for high in (0, 1):
            levels = exposed_levels(draft, axis, high)
            depths[axis].append(np.where(levels >= 0, levels + .5, np.inf))

    occupied = draft.copy()
    occupied[5:9, 12, 3] = True
    occupied[11, 12, 4] = False
    occupied[14, 12, 4] = False
    glass = (15, 12, 4)
    blocks = {tuple(cell): 'minecraft:white_concrete' for cell in np.argwhere(occupied).tolist()}
    blocks[glass] = 'minecraft:glass'
    detail = (5, 12, 3)
    protected = np.zeros_like(occupied)
    protected[detail] = True

    corrected, report = refine_outline(draft, occupied, depths, blocks, protected=protected)

    assert corrected[detail] == 'minecraft:white_concrete'
    assert all((x, 12, 3) not in corrected for x in range(6, 9))
    assert corrected[11, 12, 4] == 'minecraft:white_concrete'
    assert corrected[glass] == 'minecraft:glass'
    assert (14, 12, 4) not in corrected
    assert any(edge.get('removed') for edge in report['edges'])


def test_outline_edit_cannot_cover_a_new_outside_column_or_lose_a_mesh_column():
    np = pytest.importorskip('numpy')
    from photo2craft.outline import projection_matches

    before = np.zeros((8, 9, 10), dtype=bool)
    before[2:6, 3:7, 4:8] = True
    depths = {axis: [np.where(before.any(axis=axis), 1., np.inf)] for axis in range(3)}
    candidate = before.copy()
    candidate[6, 4, 5] = True
    assert not projection_matches(before, candidate, depths)
    candidate = before.copy()
    candidate[2, 3, :] = False
    assert not projection_matches(before, candidate, depths)
