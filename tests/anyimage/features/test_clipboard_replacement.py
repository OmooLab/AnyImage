"""Exercise clipboard replacement against real Blender images and owners."""

from io import BytesIO
from types import SimpleNamespace

from tests.support.image_objects import packed_clipboard_image
import anyimage
import bpy
import numpy as np
import pytest
from PIL import Image

from anyimage.common import image as images
from anyimage.features.clipboard import actions, operators


@pytest.fixture(autouse=True)
def clean_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    yield
    bpy.ops.wm.read_factory_settings(use_empty=True)


def clipboard_bytes(color=(40, 120, 200, 128), size=(3, 2)):
    stream = BytesIO()
    Image.new("RGBA", size, color).save(stream, format="PNG")
    return stream.getvalue()


def image_empty(image=None):
    obj = bpy.data.objects.new("Reference", None)
    obj.empty_display_type = "IMAGE"
    obj.data = image
    bpy.context.collection.objects.link(obj)
    return obj


def image_brush(image, mode="PAINT_TEXTURE"):
    brush_mode = {"SCULPT": "SCULPT", "PAINT_TEXTURE": "TEXTURE_PAINT", "PAINT_VERTEX": "VERTEX_PAINT"}
    brush = bpy.data.brushes.new("Brush", mode=brush_mode[mode])
    texture = bpy.data.textures.new("Brush Texture", type="IMAGE")
    texture.image = image
    brush.texture = texture
    return brush, texture


def view_context(*objects, mode="OBJECT", brush=None):
    return SimpleNamespace(
        area=SimpleNamespace(type="VIEW_3D", tag_redraw=lambda: None),
        space_data=SimpleNamespace(type="VIEW_3D", overlay=SimpleNamespace()),
        mode=mode, selected_objects=objects, brush=brush,
        scene=bpy.context.scene, collection=bpy.context.collection,
        view_layer=bpy.context.view_layer,
    )


def paste(context, monkeypatch, data=None, *, location=None):
    monkeypatch.setattr(operators, "read_clipboard_file", lambda: None)
    monkeypatch.setattr(operators, "read_clipboard_image", lambda: (
        clipboard_bytes() if data is None else data, ".png",
    ))
    reports = []
    operator = SimpleNamespace(
        location=location, properties=SimpleNamespace(is_property_set=lambda key: location is not None),
        report=lambda level, message: reports.append((level, message)),
    )
    result = operators.PasteClipboardImage.execute(operator, context)
    return result, reports


def test_invalid_movie_does_not_paste_thumbnail(tmp_path, monkeypatch):
    path = tmp_path / "missing.mp4"
    monkeypatch.setattr(operators, "read_clipboard_file", lambda: path)
    monkeypatch.setattr(operators, "read_clipboard_image", lambda: pytest.fail("unexpected thumbnail"))
    operator = SimpleNamespace(properties=SimpleNamespace(is_property_set=lambda key: False),
                               report=lambda level, message: None)
    before = list(bpy.data.images)
    assert operators.PasteClipboardImage.execute(operator, view_context()) == {"CANCELLED"}
    assert not bpy.data.objects and list(bpy.data.images) == before


def owner_image():
    image = bpy.data.images.new("Original.png", width=2, height=1, alpha=True)
    image.pixels[:] = (.8, .2, .1, 1) * 2
    image.pack()
    return image


def test_api_paste_creates_and_replaces_explicit_targets(monkeypatch):
    original = image_empty(owner_image())
    original.select_set(True)
    bpy.context.view_layer.objects.active = original
    monkeypatch.setattr(operators, "read_clipboard_file", lambda: None)
    monkeypatch.setattr(operators, "read_clipboard_image", lambda: (clipboard_bytes(), ".png"))
    area = next(area for area in bpy.context.screen.areas if area.type == "VIEW_3D")
    with bpy.context.temp_override(area=area):
        overlay = bpy.context.space_data.overlay
        overlay.show_overlays = overlay.show_extras = False
        ref = anyimage.paste_clipboard_image(location=(1, 2, 3))
        assert not overlay.show_overlays and not overlay.show_extras
    assert ref != original and ref.data.packed_file and tuple(ref.location) == (1, 2, 3)
    assert tuple(original.data.size) == (2, 1)
    material = bpy.data.materials.new("Material")
    material.use_nodes = True
    node = anyimage.paste_clipboard_image(material.node_tree, location=(50, 90))
    assert node.type == "TEX_IMAGE" and node.image == ref.data and tuple(node.location) == (50, 90)
    world = bpy.data.worlds.new("World")
    world.use_nodes = True
    env = anyimage.paste_clipboard_image(world)
    assert env.type == "TEX_ENVIRONMENT" and env.image == node.image
    monkeypatch.setattr(operators, "read_clipboard_image", lambda: (clipboard_bytes(size=(6, 3)), ".png"))
    assert anyimage.paste_clipboard_image(node) == node
    assert tuple(node.image.size) == (6, 3) and tuple(ref.data.size) == (3, 2)
    assert anyimage.paste_clipboard_image(original) == original
    assert tuple(original.data.size) == (6, 3)
    assert env.image == ref.data


@pytest.mark.parametrize("enabled", [True, False])
def test_paste_operator_respects_reference_overlay_preference(monkeypatch, enabled):
    context = view_context()
    overlay = context.space_data.overlay
    overlay.show_overlays = overlay.show_extras = False
    monkeypatch.setattr(operators, "addon_preferences", lambda _: SimpleNamespace(auto_material_preview=enabled))
    result, _ = paste(context, monkeypatch)
    assert result == {"FINISHED"}
    assert overlay.show_overlays == overlay.show_extras == enabled


def test_api_paste_rejects_bad_target_without_creating_an_empty(monkeypatch):
    monkeypatch.setattr(operators, "read_clipboard_image", lambda: (clipboard_bytes(), ".png"))
    with pytest.raises(ValueError, match="Image Empty"):
        anyimage.paste_clipboard_image(object())
    assert not bpy.data.objects and not bpy.data.images


def test_undo_api_paste_restores_unsaved_pixels(monkeypatch):
    monkeypatch.setattr(operators, "read_clipboard_image", lambda: (clipboard_bytes(), ".png"))
    target = image_empty(bpy.data.images.new("Source", width=2, height=1))
    target.data.pixels[:] = (.8, .2, .1, 1) * 2
    original = target.data.pixels[:]
    bpy.ops.ed.undo_push(message="Before paste")
    anyimage.paste_clipboard_image(target)
    assert bpy.ops.ed.undo() == {"FINISHED"}
    assert bpy.data.objects["Reference"].data.pixels[:] == original


def node_context(node_type, image):
    tree_type = (
        "GeometryNodeTree" if node_type.startswith("Geometry") else
        "CompositorNodeTree" if node_type.startswith("Compositor") else "ShaderNodeTree"
    )
    tree = bpy.data.node_groups.new("Image Nodes", tree_type)
    node = tree.nodes.new(node_type)
    images.assign_owner_image(node, image)
    return node, SimpleNamespace(
        area=SimpleNamespace(type="NODE_EDITOR"), mode="OBJECT", scene=bpy.context.scene,
        space_data=SimpleNamespace(tree_type=tree_type, edit_tree=tree),
    )


def test_last_image_user_preserves_identity_and_saved_content(monkeypatch, tmp_path):
    image = owner_image()
    image.use_fake_user = True
    image["custom"] = "keep"
    image[actions.CLIPBOARD_HASH_PROPERTY] = "old"
    image[actions.CLIPBOARD_CONTENT_PROPERTY] = "old baseline"
    obj = image_empty(image)
    area = bpy.context.screen.areas[0]
    area.type = "IMAGE_EDITOR"
    area.spaces.active.image = image
    obj.location = (2, 3, 4)
    obj.rotation_euler = (.2, .4, .6)
    obj.scale = (2, 1, 3)
    obj.empty_display_size = 7
    obj.empty_image_offset = (.1, -.7)
    obj.use_empty_image_alpha = False
    original_file = tmp_path / "original.png"
    original_file.write_bytes(clipboard_bytes())
    image.filepath_raw = str(original_file)
    before = (obj.matrix_basis.copy(), obj.empty_display_size, tuple(obj.empty_image_offset))
    identity = image.as_pointer()
    resources = {kind: set(getattr(bpy.data, kind)) for kind in ("images", "objects", "textures", "brushes")}

    result, reports = paste(view_context(obj), monkeypatch)

    assert result == {"FINISHED"}
    assert reports[-1][1] == "Replaced and packed Original.png"
    assert image.as_pointer() == identity and image.name == "Original.png"
    assert obj.data == image and area.spaces.active.image == image
    assert image.use_fake_user and image["custom"] == "keep"
    assert actions.CLIPBOARD_HASH_PROPERTY not in image and actions.CLIPBOARD_CONTENT_PROPERTY not in image
    assert (obj.matrix_basis, obj.empty_display_size, tuple(obj.empty_image_offset)) == before
    assert not obj.use_empty_image_alpha
    assert image.filepath_raw != str(original_file)
    assert original_file.read_bytes() == clipboard_bytes()
    assert tuple(image.size) == (3, 2) and image.packed_file
    expected = np.tile(np.array([40, 120, 200, 128], np.float32) / 255, 6)
    np.testing.assert_allclose(images.image_pixels(image), expected, atol=1 / 255)
    for kind, items in resources.items():
        assert set(getattr(bpy.data, kind)) == items
    path = str(tmp_path / "replacement.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path)
    bpy.ops.wm.open_mainfile(filepath=path)
    restored = bpy.data.images["Original.png"]
    assert tuple(restored.size) == (3, 2) and restored.packed_file
    np.testing.assert_allclose(images.image_pixels(restored), expected, atol=1 / 255)
    assert bpy.data.objects["Reference"].data == restored


@pytest.mark.parametrize("suffix", [".jpg", ".png"])
@pytest.mark.parametrize("shared", [False, True])
def test_replace_unpacked_file_image_preserves_references_and_new_alpha(suffix, shared, monkeypatch, tmp_path):
    path = tmp_path / ("Dragged" + suffix)
    Image.new("RGB", (8, 4), (200, 80, 40)).save(path)
    file_bytes = path.read_bytes()
    source = bpy.data.images.load(str(path), check_existing=False)
    assert source.source == "FILE" and not source.packed_file
    original_pixels = images.image_pixels(source)
    obj = image_empty(source)
    other = image_empty(source) if shared else None
    identity, name = source.as_pointer(), source.name
    result, reports = paste(view_context(obj), monkeypatch)
    assert result == {"FINISHED"}, reports
    destination = obj.data
    assert (destination == source) == (not shared)
    assert tuple(destination.size) == (3, 2) and destination.packed_file
    expected = np.tile(np.array([40, 120, 200, 128], np.float32) / 255, 6)
    np.testing.assert_allclose(images.image_pixels(destination), expected, atol=1 / 255)
    assert source.as_pointer() == identity and source.name == name
    assert path.read_bytes() == file_bytes
    if shared:
        assert other.data == source and not source.packed_file
        np.testing.assert_array_equal(images.image_pixels(source), original_pixels)
    destination.reload()
    np.testing.assert_allclose(images.image_pixels(destination), expected, atol=1 / 255)
    selected_name = obj.name
    blend_path = str(tmp_path / "dragged-replacement.blend")
    bpy.ops.wm.save_as_mainfile(filepath=blend_path)
    bpy.ops.wm.open_mainfile(filepath=blend_path)
    restored = bpy.data.objects[selected_name].data
    np.testing.assert_allclose(images.image_pixels(restored), expected, atol=1 / 255)


@pytest.mark.parametrize("other_kind", ["empty", "node", "brush"])
def test_shared_empty_image_isolated_then_last_user_overwritten(other_kind, monkeypatch, tmp_path):
    source = owner_image()
    obj = image_empty(source)
    if other_kind == "empty":
        other = image_empty(source)
    elif other_kind == "node":
        other, _ = node_context("ShaderNodeTexImage", source)
    else:
        other = bpy.data.textures.new("Brush Texture", type="IMAGE")
        other.image = source
    pixels = images.image_pixels(source)
    packed = bytes(source.packed_file.data)
    result, _ = paste(view_context(obj), monkeypatch)
    replacement = obj.data
    assert result == {"FINISHED"} and replacement != source
    assert source.name == "Original.png" and replacement.name.startswith("Original.png.")
    assert tuple(replacement.size) == (3, 2) and replacement.packed_file
    assert len(bpy.data.images) == 2
    assert (other.data if other_kind == "empty" else other.image) == source
    assert bytes(source.packed_file.data) == packed
    np.testing.assert_array_equal(images.image_pixels(source), pixels)
    # The selected owner now holds the only reference to its new image.
    result, _ = paste(view_context(obj), monkeypatch, clipboard_bytes(size=(4, 1)))
    assert result == {"FINISHED"} and obj.data == replacement
    assert tuple(replacement.size) == (4, 1) and len(bpy.data.images) == 2
    np.testing.assert_array_equal(images.image_pixels(source), pixels)
    if other_kind == "empty":
        selected_name, other_name, replacement_name = obj.name, other.name, replacement.name
        path = str(tmp_path / "shared-replacement.blend")
        bpy.ops.wm.save_as_mainfile(filepath=path)
        bpy.ops.wm.open_mainfile(filepath=path)
        restored = bpy.data.objects[selected_name].data
        assert restored.name == replacement_name and tuple(restored.size) == (4, 1)
        assert bpy.data.objects[other_name].data.name == "Original.png"
        np.testing.assert_array_equal(images.image_pixels(bpy.data.objects[other_name].data), pixels)


@pytest.mark.parametrize("node_type", sorted(actions.IMAGE_NODE_TYPES))
def test_shared_node_image_isolated_within_same_tree(node_type, monkeypatch):
    source = owner_image()
    node, context = node_context(node_type, source)
    other_type = (
        "GeometryNodeInputImage" if node_type == "GeometryNodeImageTexture" else
        "GeometryNodeImageTexture" if node_type == "GeometryNodeInputImage" else node_type
    )
    other = context.space_data.edit_tree.nodes.new(other_type)
    images.assign_owner_image(other, source)
    other.select = False
    before = images.image_pixels(source)
    result, _ = paste(context, monkeypatch)
    target = actions.replacement_for_context(context)
    assert result == {"FINISHED"} and target.image != source
    assert (other.image if hasattr(other, "image") else other.inputs["Image"].default_value) == source
    assert tuple(target.image.size) == (3, 2) and len(bpy.data.images) == 2
    np.testing.assert_array_equal(images.image_pixels(source), before)


@pytest.mark.parametrize("node_type", sorted(actions.IMAGE_NODE_TYPES))
def test_image_node_replacement_preserves_node_and_links(node_type, monkeypatch):
    image = owner_image()
    node, context = node_context(node_type, image)
    tree = context.space_data.edit_tree
    node.location = (50, 100)
    node.label = "Keep label"
    if node_type.startswith("Shader"):
        consumer = tree.nodes.new("ShaderNodeEmission")
        tree.links.new(node.outputs[0], consumer.inputs[0])
    elif node_type == "GeometryNodeInputImage":
        consumer = tree.nodes.new("GeometryNodeImageTexture")
        tree.links.new(node.outputs[0], consumer.inputs["Image"])
    else:
        consumer = tree.nodes.new("NodeReroute")
        tree.links.new(node.outputs[0], consumer.inputs[0])
    consumer.select = False
    nodes, links = set(tree.nodes), tuple(tree.links)
    pointer = image.as_pointer()
    assert actions.replacement_for_context(context).image == image
    assert paste(context, monkeypatch)[0] == {"FINISHED"}
    assert image.as_pointer() == pointer and tuple(image.size) == (3, 2)
    assert set(tree.nodes) == nodes and tuple(tree.links) == links
    assert tuple(node.location) == (50, 100) and node.label == "Keep label"
    assert actions.replacement_for_context(context).image == image


@pytest.mark.parametrize("kind", ["objects", "nodes"])
def test_mixed_multiselection_creates_without_replacing(kind, monkeypatch):
    image = owner_image()
    before = images.image_pixels(image)
    if kind == "objects":
        obj = image_empty(image)
        other = bpy.data.objects.new("Other", None)
        bpy.context.collection.objects.link(other)
        context = view_context(obj, other)
        count = len(bpy.data.objects)
    else:
        _, context = node_context("ShaderNodeTexImage", image)
        context.space_data.edit_tree.nodes.new("ShaderNodeValue")
        count = len(context.space_data.edit_tree.nodes)
    assert actions.replacement_for_context(context) is None
    assert paste(context, monkeypatch)[0] == {"FINISHED"}
    np.testing.assert_array_equal(images.image_pixels(image), before)
    assert (len(bpy.data.objects) if kind == "objects" else len(context.space_data.edit_tree.nodes)) == count + 1


@pytest.mark.parametrize("editor", ["VIEW_3D", "NODE_EDITOR"])
@pytest.mark.parametrize("location", [(0.0, 0.0, 0.0), (10.0, 20.0, 3.0)])
def test_redo_places_image_at_captured_location(editor, location, monkeypatch):
    if editor == "NODE_EDITOR":
        node, context = node_context("ShaderNodeTexImage", None)
        node.select = False
    else:
        context = view_context()
    assert paste(context, monkeypatch, location=location)[0] == {"FINISHED"}
    if editor == "NODE_EDITOR":
        assert tuple(context.space_data.edit_tree.nodes.active.location) == location[:2]
    else:
        assert tuple(context.view_layer.objects.active.location) == location


def test_failed_node_assignment_removes_new_node():
    existing, context = node_context("ShaderNodeTexImage", None)
    tree = context.space_data.edit_tree
    with pytest.raises(TypeError):
        actions.create_image_node(tree, "ShaderNodeTexImage", object(), None)
    assert list(tree.nodes) == [existing]


def test_linked_geometry_input_and_empty_image_slots_are_not_targets():
    image = owner_image()
    node, context = node_context("GeometryNodeImageTexture", image)
    upstream = context.space_data.edit_tree.nodes.new("GeometryNodeInputImage")
    upstream.image = image
    upstream.select = False
    context.space_data.edit_tree.links.new(upstream.outputs[0], node.inputs["Image"])
    assert actions.replacement_for_context(context) is None
    node, context = node_context("ShaderNodeTexImage", None)
    assert actions.replacement_for_context(context) is None
    assert actions.replacement_for_context(view_context(image_empty())) is None


def test_view_creation_only_adds_image_empty(monkeypatch):
    before_meshes, before_materials = set(bpy.data.meshes), set(bpy.data.materials)
    assert paste(view_context(), monkeypatch)[0] == {"FINISHED"}
    cached, reused = packed_clipboard_image(clipboard_bytes(), ".png")
    created = bpy.context.view_layer.objects.active
    assert reused and cached.users == 1
    assert created.type == "EMPTY" and created.empty_display_type == "IMAGE"
    assert created.data == cached and cached.packed_file
    assert set(bpy.data.meshes) == before_meshes
    assert set(bpy.data.materials) == before_materials


@pytest.mark.parametrize("source", ["SEQUENCE", "MOVIE", "TILED"])
def test_nonstatic_target_cancels_without_allocating(source, monkeypatch):
    image = owner_image()
    image.source = source
    obj = image_empty(image)
    before = set(bpy.data.images)
    result, reports = paste(view_context(obj), monkeypatch)
    assert result == {"CANCELLED"} and "still images" in reports[-1][1]
    assert obj.data == image and image.source == source and set(bpy.data.images) == before


def test_linked_image_cancels_without_creating_a_local_copy(tmp_path, monkeypatch):
    image = owner_image()
    path = str(tmp_path / "library.blend")
    bpy.data.libraries.write(path, {image})
    with bpy.data.libraries.load(path, link=True) as (_, loaded):
        loaded.images = [image.name]
    linked = loaded.images[0]
    obj = image_empty(linked)
    before = set(bpy.data.images)
    result, reports = paste(view_context(obj), monkeypatch)
    assert result == {"CANCELLED"} and "editable" in reports[-1][1]
    assert obj.data == linked and set(bpy.data.images) == before


@pytest.mark.parametrize("shared", [False, True])
@pytest.mark.parametrize("failure", ["decode", "commit"])
def test_failed_replacement_keeps_original_content_and_cleans_input(failure, shared, monkeypatch):
    image = owner_image()
    obj = image_empty(image)
    if shared:
        image_empty(image)
    image[actions.CLIPBOARD_HASH_PROPERTY] = "original"
    before = images.image_content_state(image)
    pixels = images.image_pixels(image)
    resources = set(bpy.data.images)
    if failure == "commit":
        restore = images.restore_image_content
        failed = False
        def fail(destination, content):
            nonlocal failed
            restore(destination, content)
            if not failed:
                failed = True
                raise RuntimeError("Commit failed")
        monkeypatch.setattr(images, "restore_image_content", fail)
    result, _ = paste(view_context(obj), monkeypatch, b"invalid image" if failure == "decode" else None)
    assert result == {"CANCELLED"}
    assert set(bpy.data.images) == resources and obj.data == image
    assert image[actions.CLIPBOARD_HASH_PROPERTY] == "original"
    assert bytes(image.packed_file.data) == before["packed"]
    assert image.filepath_raw == before["filepath"] and tuple(image.size) == before["size"]
    np.testing.assert_array_equal(images.image_pixels(image), pixels)


def test_operator_reuses_target_as_input_without_removing_it(monkeypatch):
    image, _ = packed_clipboard_image(clipboard_bytes(), ".png")
    obj = image_empty(image)
    before = set(bpy.data.images)
    pixels = images.image_pixels(image)
    assert paste(view_context(obj), monkeypatch)[0] == {"FINISHED"}
    assert obj.data == image and set(bpy.data.images) == before
    np.testing.assert_array_equal(images.image_pixels(image), pixels)
    assert actions.CLIPBOARD_HASH_PROPERTY not in image


def test_new_brush_paste_preserves_cached_reference_image(monkeypatch):
    assert paste(view_context(), monkeypatch)[0] == {"FINISHED"}
    reference = bpy.context.view_layer.objects.active
    source = reference.data
    pixels = images.image_pixels(source)
    alpha_mode = source.alpha_mode
    brush = bpy.data.brushes.new("Clipboard Brush", mode="SCULPT")
    context = view_context(mode="SCULPT", brush=brush)

    assert paste(context, monkeypatch)[0] == {"FINISHED"}
    assert reference.data == source and source.alpha_mode == alpha_mode
    np.testing.assert_array_equal(images.image_pixels(source), pixels)
    assert brush.texture.image != source and brush.texture.image.alpha_mode == "STRAIGHT"
    assert brush.texture.image.colorspace_settings.name == "Linear Rec.709"
    assert packed_clipboard_image(clipboard_bytes(), ".png") == (source, True)


@pytest.mark.parametrize("mode", ["SCULPT", "PAINT_TEXTURE", "PAINT_VERTEX"])
def test_existing_brush_replaces_content_without_changing_settings(mode, monkeypatch):
    image = owner_image()
    brush, texture = image_brush(image, mode)
    brush.texture_slot.map_mode = "VIEW_PLANE"
    brush.stencil_dimension = (123, 456)
    brush.color = (.2, .5, .7)
    state = (tuple(brush.color), tuple(brush.stencil_dimension), brush.texture_slot.map_mode)
    previews = []
    monkeypatch.setattr(operators, "set_brush_preview", lambda *args: previews.append(args))
    original, _ = packed_clipboard_image(clipboard_bytes(), ".png")
    pixels = images.image_pixels(original)
    original_state = images.image_content_state(original)
    from anyimage.common.color_image import color_compensation, create_material_color_image
    reference = create_material_color_image(original, compensation=color_compensation(bpy.context.scene))
    expected = images.image_pixels(reference)
    bpy.data.images.remove(reference)
    before = {kind: set(getattr(bpy.data, kind)) for kind in ("images", "brushes", "textures")}
    context = view_context(image_empty(), image_empty(), mode=mode, brush=brush)
    for _ in range(2):
        assert paste(context, monkeypatch)[0] == {"FINISHED"}
        assert brush.texture == brush.texture_slot.texture == texture and texture.image == image
        assert (tuple(brush.color), tuple(brush.stencil_dimension), brush.texture_slot.map_mode) == state
        assert image.colorspace_settings.name == "Linear Rec.709" and image.alpha_mode == "STRAIGHT"
        np.testing.assert_array_equal(images.image_pixels(image), expected)
        np.testing.assert_array_equal(images.image_pixels(original), pixels)
        assert bytes(original.packed_file.data) == original_state["packed"]
        for kind, items in before.items():
            assert set(getattr(bpy.data, kind)) == items
    assert len(previews) == (2 if mode == "PAINT_TEXTURE" else 0)


def test_new_brush_paste_after_switching_previous_texture_to_clouds(monkeypatch):
    brush = bpy.data.brushes.new("Paint", mode="SCULPT")
    context = view_context(mode="SCULPT", brush=brush)
    assert paste(context, monkeypatch)[0] == {"FINISHED"}
    previous_name = brush.texture.name
    brush.texture.type = "CLOUDS"
    assert paste(context, monkeypatch)[0] == {"FINISHED"}
    assert bpy.data.textures[previous_name].type == "CLOUDS"
    assert brush.texture.type == "IMAGE" and brush.texture.image.packed_file
    assert tuple(brush.texture.image.size) == (3, 2)


def test_brush_replacement_preserves_linear_hdr(monkeypatch):
    destination = owner_image()
    brush, texture = image_brush(destination)
    source = bpy.data.images.new("HDR color", width=2, height=1, alpha=True, float_buffer=True)
    source.colorspace_settings.name = "Linear Rec.709"
    source.alpha_mode = "PREMUL"
    source.file_format = "OPEN_EXR"
    pixels = np.array([8, 2, .5, .25, 12, 3, 1, 0], np.float32)
    source.pixels.foreach_set(pixels)
    source.pack()
    monkeypatch.setattr(operators, "set_brush_preview", lambda *args: None)
    context = view_context(mode="PAINT_TEXTURE", brush=brush)
    actions.replace_pasted_image(actions.replacement_for_context(context), source, context.scene)
    assert brush.texture == texture and texture.image == destination
    assert destination.is_float and destination.colorspace_settings.name == "Linear Rec.709"
    assert destination.alpha_mode == "PREMUL"
    np.testing.assert_array_equal(images.image_pixels(destination), pixels)
    np.testing.assert_array_equal(images.image_pixels(source), pixels)


def test_preview_failure_keeps_committed_content_and_cleans_temporary_images(monkeypatch):
    image = owner_image()
    brush, texture = image_brush(image)
    def fail(*args):
        raise RuntimeError("Preview failed")
    monkeypatch.setattr(operators, "set_brush_preview", fail)
    before = set(bpy.data.images)
    result, reports = paste(view_context(mode="PAINT_TEXTURE", brush=brush), monkeypatch)
    assert result == {"FINISHED"} and reports[-1] == ({"WARNING"}, "Preview failed")
    assert tuple(image.size) == (3, 2) and image.packed_file
    assert brush.texture == texture and texture.image == image and set(bpy.data.images) == before


@pytest.mark.parametrize("reference", ["image", "texture", "mask"])
def test_brush_replacement_isolates_shared_image_and_texture(reference, monkeypatch):
    source = owner_image()
    pixels = images.image_pixels(source)
    brush, texture = image_brush(source)
    brush.texture_slot.map_mode = "VIEW_PLANE"
    brush.stencil_dimension = (100, 200)
    brush.color = (.3, .5, .7)
    other = bpy.data.brushes.new("Other Brush", mode="TEXTURE_PAINT")
    if reference == "image":
        other.texture = bpy.data.textures.new("Other Texture", type="IMAGE")
        other.texture.image = source
    elif reference == "texture":
        other.texture = texture
    else:
        brush.mask_texture = texture
    state = (tuple(brush.color), tuple(brush.stencil_dimension), brush.texture_slot.map_mode)
    texture_count = len(bpy.data.textures)
    monkeypatch.setattr(operators, "set_brush_preview", lambda *_: None)
    context = view_context(mode="PAINT_TEXTURE", brush=brush)
    result, _ = paste(context, monkeypatch)
    replacement = brush.texture.image
    assert result == {"FINISHED"} and replacement != source
    assert tuple(replacement.size) == (3, 2) and len(bpy.data.images) == 2
    assert (tuple(brush.color), tuple(brush.stencil_dimension), brush.texture_slot.map_mode) == state
    assert (brush.texture == texture) == (reference == "image")
    assert brush.texture_slot.texture == brush.texture
    assert len(bpy.data.textures) == texture_count + (reference != "image")
    if reference == "mask":
        assert brush.mask_texture == texture and texture.image == source
    else:
        assert other.texture.image == source
    np.testing.assert_array_equal(images.image_pixels(source), pixels)
    destination_texture = brush.texture
    assert paste(context, monkeypatch, clipboard_bytes(size=(1, 4)))[0] == {"FINISHED"}
    assert brush.texture == destination_texture and brush.texture.image == replacement
    assert tuple(replacement.size) == (1, 4) and len(bpy.data.images) == 2
    assert len(bpy.data.textures) == texture_count + (reference != "image")
    np.testing.assert_array_equal(images.image_pixels(source), pixels)


def test_failed_shared_assignment_restores_binding_and_releases_new_image(monkeypatch):
    source = owner_image()
    obj = image_empty(source)
    other = image_empty(source)
    pixels = images.image_pixels(source)
    def fail(owner, image):
        images.assign_owner_image(owner, image)
        if image != source:
            raise RuntimeError("Assignment failed")
    monkeypatch.setattr(actions, "assign_owner_image", fail)
    result, _ = paste(view_context(obj), monkeypatch)
    assert result == {"CANCELLED"} and obj.data == other.data == source
    assert len(bpy.data.images) == 1
    np.testing.assert_array_equal(images.image_pixels(source), pixels)
