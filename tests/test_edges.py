import pytest


@pytest.mark.parametrize('target', [(1, 0, 0), (0, 1, 0), (0, 1, 1)])
def test_selected_edge_gap_is_restored_in_horizontal_vertical_and_diagonal_runs(target):
    np = pytest.importorskip('numpy')
    from photo2craft.edges import apply_edge_gaps, find_edge_gaps

    occupied = np.zeros((13, 13, 13), dtype=bool)
    step = np.asarray(target)
    start = np.array((1, 1, 2))
    gap = tuple(start + 4 * step)
    outward = 1 if target[0] else 0
    backing = np.eye(3, dtype=int)[outward]
    for index in range(9):
        cell = start + index * step
        occupied[tuple(cell + backing)] = True
        if index != 4:
            occupied[tuple(cell)] = True
    blocks = {tuple(cell): 'minecraft:stone_bricks' for cell in np.argwhere(occupied)}
    found = find_edge_gaps(occupied, blocks, np.zeros_like(occupied))
    number = next(i for i, record in enumerate(found, 1) if record.cells == (gap,))

    unchanged, _ = apply_edge_gaps(occupied, found, ())
    assert not unchanged
    added, report = apply_edge_gaps(occupied, found, [number])
    assert added == {gap: 'minecraft:stone_bricks'}
    assert report['applied'] == [{'id': number, 'added': 1}]
    np.testing.assert_array_equal(np.asarray(found[number - 1].step), target)
    assert not occupied[gap]


def test_edge_repair_keeps_protected_air_and_separate_materials():
    np = pytest.importorskip('numpy')
    from photo2craft.edges import apply_edge_gaps, find_edge_gaps

    occupied = np.zeros((2, 2, 11), dtype=bool)
    occupied[0, 0, 1:10] = True
    occupied[1, 0, 1:10] = True
    occupied[0, 0, 5] = False
    blocks = {tuple(cell): 'minecraft:stone_bricks' for cell in np.argwhere(occupied)}
    protected = np.zeros_like(occupied)
    protected[0, 0, 5] = True

    gaps = find_edge_gaps(occupied, blocks, protected)
    added, report = apply_edge_gaps(occupied, gaps, [1])
    assert not added and report['skipped'] == [{'id': 1, 'reason': 'protected_opening'}]

    protected[:] = False
    for z in range(6, 10):
        blocks[0, 0, z] = 'minecraft:oak_planks'
    gaps = find_edge_gaps(occupied, blocks, protected)
    added, report = apply_edge_gaps(occupied, gaps, [1])
    assert not added and report['skipped'] == [{'id': 1, 'reason': 'ambiguous_material'}]


@pytest.mark.parametrize('size,backed', [(4, True), (2, False)])
def test_open_span_needs_short_gap_and_backing(size, backed):
    np = pytest.importorskip('numpy')
    from photo2craft.edges import find_edge_gaps

    occupied = np.zeros((2, 1, 15), dtype=bool)
    occupied[:, 0, 1:14] = True
    occupied[0, 0, 5:5 + size] = False
    occupied[1, 0, 5:5 + size] = backed
    blocks = {tuple(cell): 'minecraft:stone_bricks' for cell in np.argwhere(occupied)}
    assert not find_edge_gaps(occupied, blocks, np.zeros_like(occupied))


def test_replay_rejects_scans_from_another_scene_and_changed_candidates(tmp_path):
    import json

    pytest.importorskip('numpy')
    from photo2craft.edge_review import EDGE_REVIEW_FORMAT, check_reviewed_candidates, load_edge_scan

    path = tmp_path / 'edge-candidates.json'
    inputs = {'blocks_sha256': 'reviewed', 'mesh_sha256': 'same-model'}
    record = {'id': 1, 'cells': [[4, 0, 0]], 'material': 'minecraft:stone_bricks'}
    path.write_text(json.dumps({'format': EDGE_REVIEW_FORMAT, 'inputs': inputs,
                               'candidates': [record | {'detail': {'image': 'edge-details/001.jpg'}}]}),
                    encoding='utf-8')

    scan = load_edge_scan(path, inputs)
    check_reviewed_candidates(scan, [record], [1])
    with pytest.raises(ValueError, match='같은|달라졌습니다'):
        load_edge_scan(path, inputs | {'blocks_sha256': 'edited'})
    with pytest.raises(ValueError, match='좌표나 검증 조건'):
        check_reviewed_candidates(scan, [record | {'cells': [[4, 1, 0]]}], [1])
