from types import SimpleNamespace
from unittest.mock import Mock

import anyimage
import bpy
import pytest

from anyimage.menus import SeamlessGroupMenu
from anyimage.features.seamless import (
    CreateSeamlessGroup, SetSeamlessGroup, compositor, group_crypto, members, seamless_groups,
)
from anyimage.panels import SeamlessGroupsPanel


@pytest.fixture
def scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.utils.register_class(CreateSeamlessGroup)
    bpy.utils.register_class(SetSeamlessGroup)
    bpy.ops.mesh.primitive_cube_add()
    bpy.context.object.name = "A"
    yield bpy.context.scene
    bpy.utils.unregister_class(SetSeamlessGroup)
    bpy.utils.unregister_class(CreateSeamlessGroup)
    bpy.ops.wm.read_factory_settings(use_empty=True)


def create(label):
    assert bpy.ops.anyimage.create_seamless_group(group_name=label) == {"FINISHED"}
    return seamless_groups(bpy.context.scene)[-1][0]


def test_api_groups_follow_explicit_objects_and_node(scene, monkeypatch):
    preview = Mock()
    monkeypatch.setattr("anyimage.features.seamless.preview_group", preview)
    a = bpy.context.object
    bpy.ops.mesh.primitive_cube_add()
    b = bpy.context.object
    node = anyimage.create_seamless_group([a])
    assert node.label == a.name
    assert members(group_crypto(node)) == {a.name}
    other = anyimage.create_seamless_group([a])
    assert other.label == "A.001"
    assert anyimage.set_seamless_group([b], node) == (b,)
    assert members(group_crypto(node)) == {a.name, b.name}
    assert members(group_crypto(other)) == {a.name}
    anyimage.set_seamless_group([a], None)
    assert members(group_crypto(node)) == {b.name}
    assert not members(group_crypto(other))
    assert bpy.context.object == b
    preview.assert_not_called()


def test_api_groups_reject_invalid_targets_without_changing_compositor(scene):
    with pytest.raises(ValueError, match="renderable"):
        anyimage.create_seamless_group([])
    assert not compositor(scene)
    node = create("Rock")
    with pytest.raises(RuntimeError, match="Seamless node"):
        anyimage.set_seamless_group([bpy.context.object], group_crypto(node))
    assert bpy.ops.anyimage.set_seamless_group(node_name="Removed") == {"CANCELLED"}
    assert members(group_crypto(node)) == {"A"}


def test_chain_and_members(scene):
    a = create("Rock")
    assert a.node_tree.color_tag == "FILTER"
    assert list(a.inputs.keys())[:4] == ["Image", "Depth", "Matte", "ID"]
    assert a.inputs["Matte"].hide_value
    assert a.inputs["Depth Tolerance"].default_value == pytest.approx(0.2)
    assert list(a.outputs.keys()) == ["Image", "Blend"]
    assert a.node_tree.interface.items_tree["Transition Width"].max_value == pytest.approx(0.2)
    downstream = [link.to_socket for link in a.outputs["Image"].links]
    bpy.ops.mesh.primitive_cube_add()
    bpy.context.object.name = r"B,C\D"
    b = create("Road")
    assert b.inputs["Image"].links[0].from_node == a
    assert b.inputs["Depth"].links[0].from_socket == a.inputs["Depth"].links[0].from_socket
    assert [link.to_socket for link in b.outputs["Image"].links] == downstream
    assert group_crypto(a) != group_crypto(b)
    assert b.inputs["ID"].links[0].from_socket == group_crypto(b).outputs["Pick"]
    bpy.data.objects["A"].select_set(True)
    assert bpy.ops.anyimage.set_seamless_group(node_name=a.name) == {"FINISHED"}
    assert members(group_crypto(a)) == {"A", r"B,C\D"}
    assert members(group_crypto(b)) == {r"B,C\D"}
    layout = Mock()
    rows = [Mock(), Mock()]
    layout.row.side_effect = rows
    SeamlessGroupMenu.draw(SimpleNamespace(layout=layout), bpy.context)
    assert not rows[0].enabled and rows[1].enabled
    assert rows[0].operator.call_args.kwargs["icon"] == "CHECKMARK"
    layout.separator.assert_called_once_with()
    assert layout.operator.call_args.kwargs["text"] == "None"
    bpy.ops.ed.undo_push(message="Before None")
    assert bpy.ops.anyimage.set_seamless_group("EXEC_DEFAULT", True, node_name="") == {"FINISHED"}
    assert not members(group_crypto(a)) and not members(group_crypto(b))
    assert bpy.ops.ed.undo() == {"FINISHED"}
    assert [members(group_crypto(n)) for n, _ in seamless_groups(bpy.context.scene)] == [
        {"A", r"B,C\D"}, {r"B,C\D"}]
    assert bpy.ops.ed.redo() == {"FINISHED"}
    assert [members(group_crypto(n)) for n, _ in seamless_groups(bpy.context.scene)] == [set(), set()]


def test_manual_edits(scene):
    a = create("Rock")
    tree = compositor(scene)
    b = tree.nodes.new("CompositorNodeGroup")
    b.node_tree = a.node_tree
    b.label = a.label
    for key in ("ID", "Matte"):
        tree.links.new(a.inputs[key].links[0].from_socket, b.inputs[key])
    assert len({label for _, label in seamless_groups(scene)}) == 2
    bpy.ops.mesh.primitive_cube_add()
    assert bpy.ops.anyimage.set_seamless_group(node_name=b.name) == {"FINISHED"}
    assert members(group_crypto(a)) == {"A"}
    assert members(group_crypto(b)) == {"A", bpy.context.object.name}
    tree.links.remove(b.inputs["Matte"].links[0])
    assert bpy.ops.anyimage.set_seamless_group(node_name="") == {"CANCELLED"}
    assert not b.inputs["Matte"].is_linked
    tree.nodes.remove(b)
    a.label = ""
    layout = Mock()
    SeamlessGroupsPanel.draw(SimpleNamespace(layout=layout), bpy.context)
    layout.label.assert_called_once_with(text=a.name, translate=False)
    other = bpy.data.scenes.new("Empty")
    assert seamless_groups(other) == [] and not compositor(other)
    tree.nodes.new("CompositorNodeRLayers")
    assert bpy.ops.anyimage.create_seamless_group(group_name="Ambiguous") == {"CANCELLED"}
    assert len(seamless_groups(scene)) == 1


def test_default_name_and_preview(scene, monkeypatch):
    context = SimpleNamespace(scene=scene, object=bpy.context.object, window_manager=Mock())
    dialog = SimpleNamespace()
    CreateSeamlessGroup.invoke(dialog, context, None)
    assert dialog.group_name == "A"
    preview = Mock()
    monkeypatch.setattr("anyimage.features.seamless.preview_group", preview)
    node = create("A")
    CreateSeamlessGroup.invoke(dialog, context, None)
    assert dialog.group_name == "A.001"
    bpy.ops.mesh.primitive_cube_add()
    assert bpy.ops.anyimage.set_seamless_group(node_name=node.name) == {"FINISHED"}
    assert bpy.ops.anyimage.set_seamless_group(node_name="") == {"FINISHED"}
    assert preview.call_count == 2


def test_seamless_layout(scene):
    a = create("Rock")
    point = a.outputs["Image"].links[0].to_node
    assert point.type == "REROUTE"
    bpy.ops.mesh.primitive_cube_add()
    b = create("Road")
    for node in (a, b):
        crypto = group_crypto(node)
        assert crypto.hide and crypto.width == node.width
        assert crypto.location.x == node.location.x
        assert crypto.location.y == node.location.y + 50
    assert point.location.x > b.location.x + b.width
    targets = [link.to_node for link in point.outputs[0].links]
    assert len(targets) == 2
    assert targets[0].location.x == targets[1].location.x == point.location.x + 160
    assert abs(targets[0].location.y - targets[1].location.y) == 80
