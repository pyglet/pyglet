from __future__ import annotations

import pyglet

# Parsing an OBJ file does not need a GL context/window.
pyglet.options["shadow_window"] = False

from pyglet.model.codecs.obj import parse_obj_file  # noqa: E402

VERTICES = "v 0 0 0\nv 1 0 0\nv 0 1 0\nv 1 1 0\n"


def _write(tmp_path, obj_text, mtl_text=None):
    if mtl_text is not None:
        (tmp_path / "test.mtl").write_text(mtl_text)
    obj_path = tmp_path / "test.obj"
    obj_path.write_text(obj_text)
    return str(obj_path)


def test_usemtl_groups_keep_their_materials(tmp_path):
    path = _write(
        tmp_path,
        "mtllib test.mtl\no thing\n" + VERTICES
        + "usemtl red\nf 1 2 3\nusemtl blue\nf 2 4 3\n",
        "newmtl red\nKd 1 0 0\nnewmtl blue\nKd 0 0 1\n",
    )
    meshes = parse_obj_file(path)
    assert [m.primitives[0].material.name for m in meshes] == ["red", "blue"]
    assert [m.primitives[0].attributes[0].count for m in meshes] == [3, 3]


def test_group_statement_starts_a_new_mesh(tmp_path):
    path = _write(
        tmp_path,
        VERTICES + "g first\nf 1 2 3\ng second\nf 2 4 3\n",
    )
    meshes = parse_obj_file(path)
    assert [m.name for m in meshes] == ["first", "second"]


def test_unknown_material_falls_back_to_default(tmp_path):
    path = _write(
        tmp_path,
        "mtllib test.mtl\n" + VERTICES + "usemtl missing\nf 1 2 3\n",
        "newmtl red\nKd 1 0 0\n",
    )
    meshes = parse_obj_file(path)
    assert meshes[0].primitives[0].material is not None
    assert meshes[0].primitives[0].material.name == "Default"
