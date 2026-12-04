from types import SimpleNamespace

import pytest


def test_photo_corner_requires_adjacent_walls():
    pytest.importorskip('numpy')
    from photo2craft.wall_registration import PhotoStructure, shared_photo_edges

    structure = PhotoStructure(building_outline_xy=[(100, 100), (900, 100), (900, 800), (100, 800)],
                               walls=[{'id': 'left', 'outline_xy': [(100, 100), (500, 100), (500, 800), (100, 800)]},
                                      {'id': 'right', 'outline_xy': [(505, 100), (900, 100), (900, 800), (505, 800)]},
                                      {'id': 'below', 'outline_xy': [(505, 820), (900, 820), (900, 950), (505, 950)]}])
    assert set(shared_photo_edges(structure, (100, 100))) == {(0, 1)}


def test_one_strong_wall_does_not_confirm_camera_orientation():
    np = pytest.importorskip('numpy')
    from photo2craft.wall_registration import alignment_records

    structure = SimpleNamespace(walls=[SimpleNamespace(id='main'), SimpleNamespace(id='wing')])
    walls = [SimpleNamespace(label='W1', direction='front'), SimpleNamespace(label='W2', direction='left')]
    best = SimpleNamespace(silhouette_overlap=.81, score=.75, assignment={0: 0, 1: 1},
                           wall_scores=np.array([[.69, .12], [.04, .16]]))
    results = alignment_records([best], structure, walls)
    assert [result['status'] for result in results] == ['held', 'held']
    assert results[0]['reason'] == 'insufficient_independent_wall_support'

    best.wall_scores[1, 1] = .42
    results = alignment_records([best], structure, walls)
    assert [result['status'] for result in results] == ['linked', 'linked']


def test_photo_wall_cut_requires_contrast_on_both_sides_of_a_long_edge():
    np = pytest.importorskip('numpy')
    from photo2craft.photo_wall_edges import wall_cuts

    polygon = [(100, 100), (900, 100), (900, 900), (100, 900)]
    photo = np.full((160, 220), 75., dtype=float)
    photo[:, 107:] = 150
    [cut] = wall_cuts(photo, polygon)
    assert all(470 <= x <= 510 for x, _ in cut.line)
    assert cut.line[0][1] == 100 and cut.line[1][1] == 900

    photo[:, 107:] = 75
    photo[:, 107:111] = 150
    assert not wall_cuts(photo, polygon)


def test_wall_cut_requires_a_shared_glb_corner():
    np = pytest.importorskip('numpy')
    from photo2craft.wall_registration import split_projection_reason

    baseline = SimpleNamespace(silhouette_overlap=.70)
    candidate = SimpleNamespace(assignment={0: 0, 1: 1}, wall_scores=np.array([[.61, .10], [.05, .43]]),
                                edge_scores={}, silhouette_overlap=.69)
    walls = [SimpleNamespace(direction='front'), SimpleNamespace(direction='left')]
    assert split_projection_reason(baseline, candidate, 0, 1, walls) == 'split_corner_not_supported'

    candidate.edge_scores[0, 1] = .72
    assert split_projection_reason(baseline, candidate, 0, 1, walls) is None


def test_independent_wall_can_resolve_a_direction_with_repeated_support():
    pytest.importorskip('numpy')
    from photo2craft.wall_registration import validation_winner

    first, second = ('right', 'back'), ('left', 'front')
    groups = {first: {'poses': 3, 'median_overlap': {'wing': .165}},
              second: {'poses': 2, 'median_overlap': {'wing': .236}}}
    assert validation_winner(groups, ['wing']) == (second, ['wing'])

    groups[second]['poses'] = 1
    assert validation_winner(groups, ['wing']) == (None, [])

    groups[second]['poses'] = 2
    groups[first]['median_overlap']['annex'] = .30
    groups[second]['median_overlap']['annex'] = .19
    assert validation_winner(groups, ['wing', 'annex']) == (None, [])


def test_orientation_check_excludes_walls_overlapping_the_fit_regions():
    pytest.importorskip('numpy')
    from photo2craft.wall_registration import PhotoStructure, independent_wall_indices

    def rectangle(x0, x1):
        return [(x0, 100), (x1, 100), (x1, 800), (x0, 800)]

    structure = PhotoStructure(building_outline_xy=rectangle(100, 950), walls=[
        {'id': 'left', 'outline_xy': rectangle(100, 380)},
        {'id': 'right', 'outline_xy': rectangle(380, 620)},
        {'id': 'duplicate', 'outline_xy': rectangle(300, 710)},
        {'id': 'wing', 'outline_xy': rectangle(680, 950)},
    ])
    assert independent_wall_indices(structure, (0, 1)) == [3]
