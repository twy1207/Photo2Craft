import pytest


def solid_depths(np, shape):
    return {axis: [np.full(tuple(size for i, size in enumerate(shape) if i != axis), height)
                   for height in (2., 5.)] for axis in range(3)}


def test_floor_surface_fills_only_anchored_cells_and_keeps_protected_steps():
    np = pytest.importorskip('numpy')
    from photo2craft.floor import FloorPlan, apply_floor_plan

    original = np.zeros((8, 8, 8), dtype=bool)
    original[1:3, 4, 3] = True
    original[3:6, 3, 3] = True
    original[3, 3, 4] = True
    original[3, 5, 2] = True
    air = np.zeros_like(original)
    air[3, 4, 4] = True
    plan = FloorPlan.model_validate({'regions': [{'mode': 'surface', 'x': [1, 6], 'z': [2, 4], 'y': 4}],
                                    'protected': [{'x': [4, 4], 'z': [3, 3]}]})

    final, report = apply_floor_plan(original, original, solid_depths(np, original.shape), plan, protected_air=air)

    assert np.argwhere(final & ~original).tolist() == [[3, 4, 3]]
    assert final[original].all()
    assert report['added'] == 1
    assert report['regions'][0]['anchors'] == 2


def test_floor_foundation_extends_a_wall_to_the_level_without_filling_empty_columns():
    np = pytest.importorskip('numpy')
    from photo2craft.floor import FloorPlan, apply_floor_plan

    original = np.zeros((8, 8, 8), dtype=bool)
    original[1, 1:5, 3] = True
    original[2, 3:6, 3] = True
    original[3, 3:7, 3] = True
    original[2, 3, 4] = True
    plan = FloorPlan.model_validate({'regions': [{'mode': 'foundation', 'x': [1, 4], 'z': [3, 4], 'y': 1}],
                                    'protected': [{'x': [3, 3], 'z': [3, 3]}]})

    final, report = apply_floor_plan(original, original, solid_depths(np, original.shape), plan)

    assert np.argwhere(final & ~original).tolist() == [[2, 1, 3], [2, 2, 3]]
    assert final[original].all()
    assert report['added'] == 2
    with pytest.raises(ValueError, match='격자'):
        plan.validate_grid((3, 8, 8))


def test_floor_plan_detects_and_preserves_a_through_opening():
    np = pytest.importorskip('numpy')
    from photo2craft.floor import FloorPlan, apply_floor_plan

    original = np.zeros((8, 8, 8), dtype=bool)
    original[2, 4, 1] = True
    original[2, 3, 2:4] = True
    depths = solid_depths(np, original.shape)
    plan = FloorPlan.model_validate({'regions': [{'mode': 'surface', 'x': [1, 3], 'z': [1, 3], 'y': 4}]})
    _, unprotected = apply_floor_plan(original, original, depths, plan)
    assert unprotected['added'] == 2
    for side in depths[0]:
        side[4:6, 2:5] = np.inf

    final, report = apply_floor_plan(original, original, depths, plan)

    np.testing.assert_array_equal(final, original)
    assert report['added'] == 0


def test_photo_foundation_levels_grounded_columns_and_preserves_steps_and_high_undersides():
    np = pytest.importorskip('numpy')
    from photo2craft.photo_foundation import level_foundation_volume
    from photo2craft.surfaces import exposed_levels

    occupied = np.zeros((8, 12, 6), dtype=bool)
    occupied[1, 1:9, 2] = True
    occupied[2, 4:9, 2] = True
    occupied[3, 1:9, 2] = True
    occupied[4, 8:10, 2] = True
    occupied[5, 4:9, 2] = True
    footprint = np.zeros((8, 6), dtype=bool)
    footprint[1:6, 2] = True
    protected = np.zeros_like(occupied)
    protected[3, 1, 2] = True
    protected[5, 3, 2] = True

    after, selected, terrain, protected_columns = level_foundation_volume(
        occupied, footprint, 2, np.zeros_like(footprint), protected)
    assert np.argwhere(selected).tolist() == [[1, 2], [2, 2]]
    assert (exposed_levels(after, 1, 0)[selected] == 2).all()
    assert protected_columns == 2 and not terrain.any()
    np.testing.assert_array_equal(after[3:], occupied[3:])


def test_photo_foundation_allows_detached_ground_cleanup_but_checks_upper_connections():
    np = pytest.importorskip('numpy')
    from photo2craft.photo_foundation import retains_structure_connections

    before = np.zeros((6, 8, 4), dtype=bool)
    before[1, 1:7, 1] = True
    before[3, 1:7, 1] = True
    before[2, 1, 1] = True
    before[5, 0, 3] = True
    after = before.copy()
    after[5, 0, 3] = False
    assert retains_structure_connections(before, after, 5)
    after[2, 1, 1] = False
    assert not retains_structure_connections(before, after, 5)
