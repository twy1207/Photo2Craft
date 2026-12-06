import pytest


def test_select_components_protects_glass_largest_mesh_group_and_glb_silhouette():
    np = pytest.importorskip('numpy')
    from photo2craft.component_review import select_components

    body = np.zeros((9, 10, 11), dtype=bool)
    body[1:4, 1:4, 1:4] = True
    scrap, glass, attached, visible = (5, 5, 4), (6, 5, 5), (6, 7, 8), (8, 9, 10)
    occupied = body.copy()
    for cell in (scrap, glass, attached, visible):
        occupied[cell] = True
    glb = body.copy()
    glb[visible] = True
    depths = {axis: [np.where(glb.any(axis=axis), 1., np.inf)] for axis in range(3)}
    records = [
        {'cells': [list(cell)], 'materials': {material: 1}, 'touches_largest_glb_group': main}
        for cell, material, main in [(scrap, 'minecraft:stone_bricks', False), (glass, 'minecraft:glass', False),
                                     (attached, 'minecraft:stone_bricks', True), (visible, 'minecraft:stone_bricks', False)]
    ]

    corrected, removed, held = select_components(occupied, records, [1, 2, 3, 4], depths)

    assert removed == [1]
    assert [(item['id'], item['reason']) for item in held] == [
        (2, 'protected_structure'), (3, 'protected_structure'), (4, 'glb_silhouette'),
    ]
    assert not corrected[scrap]
    assert corrected[glass] and corrected[attached] and corrected[visible]
    assert corrected[body].all()


def test_component_evidence_locates_a_separate_mesh_fragment():
    np = pytest.importorskip('numpy')
    trimesh = pytest.importorskip('trimesh')
    from photo2craft.component_review import component_evidence
    from photo2craft.mesh import voxelize
    from photo2craft.surfaces import mesh_depths
    from photo2craft.topology import components

    box = trimesh.creation.box(extents=[3.2, 3.2, 3.2])
    box.apply_translation([3, 3, 3])
    vertices = np.vstack((box.vertices, [[7.2, 7.2, 7.4], [7.8, 7.2, 7.4], [7.2, 7.8, 7.4]]))
    faces = np.vstack((box.faces, [len(vertices) - 3, len(vertices) - 2, len(vertices) - 1]))
    shape = np.array([9, 9, 9])
    occupied = voxelize(vertices, faces, shape)
    parts = sorted(components(occupied), key=len, reverse=True)
    materials = {tuple(cell): 'minecraft:white_concrete' for cell in np.argwhere(occupied).tolist()}

    records = component_evidence(occupied, parts, materials, vertices, faces, mesh_depths(vertices, faces, shape))

    assert records[0]['cells'] == [[7, 7, 7]]
    assert records[0]['supporting_glb_face_groups'] == [1]
    assert records[0]['enclosed_cells'] == 0
    assert not records[0]['touches_largest_glb_group']
