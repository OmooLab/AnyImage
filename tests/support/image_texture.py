from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch

import bpy
import numpy as np
import pytest

from anyimage.common.animation import current_frame
from anyimage.common.image import image_rgba
from anyimage.common.image_target import ImageEditTarget
from anyimage.features.upscale import Upscale, load_upscale_result
from anyimage.runtime import runtime


@pytest.fixture
def texture():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    material = bpy.data.materials.new("Texture material")
    material.use_nodes = True
    material.use_fake_user = True
    tree = material.node_tree
    node = tree.nodes.new("ShaderNodeTexImage")
    node.name = "Source texture"
    node.image = bpy.data.images.new("Texture.png", width=4, height=3, alpha=True)
    node.image.pixels.foreach_set(np.tile([0.2, 0.4, 0.6, 0.75], 12).astype(np.float32))
    node.image.pack()
    node.location = (-400, 100)
    node.interpolation = "Closest"
    node.extension = "CLIP"
    node.projection = "BOX"
    tree.nodes.active = node
    tree.links.new(node.outputs["Color"], tree.nodes.get("Principled BSDF").inputs["Base Color"])
    yield node
    bpy.ops.wm.read_factory_settings(use_empty=True)


@pytest.fixture
def hdr_texture(texture):
    image = bpy.data.images.new("HDR source", width=4, height=3, alpha=True, float_buffer=True)
    image.alpha_mode = "PREMUL"
    rgba = np.tile([4.0, 2.0, -0.25, 0.5], (3, 4, 1)).astype(np.float32)
    rgba[0, 0] = [9, 3, -0.5, 0]
    rgba[2, 3] = [25, 12, 6, 1]
    image.pixels.foreach_set(np.flipud(rgba).ravel())
    texture.image = image
    return texture


def texture_context(node, **space_options):
    return SimpleNamespace(
        space_data=SimpleNamespace(
            type="NODE_EDITOR", tree_type="ShaderNodeTree", shader_type="OBJECT",
            edit_tree=node.id_data, id=bpy.data.materials["Texture material"], **space_options,
        ),
        object=None,
        scene=SimpleNamespace(anyimage_settings=SimpleNamespace(), frame_current=bpy.context.scene.frame_current),
        view_layer=bpy.context.view_layer,
    )


def capture_frame(context):
    """Bind the edit target and read its displayed frame."""
    target = ImageEditTarget.bind(context)
    with current_frame(target.owner, context.scene.frame_current) as image:
        return target, image_rgba(image)


def write_result(directory, filename="upscale.npy"):
    path = directory / filename
    if filename == "alpha.npy":
        np.save(path, np.full((1, 3, 4), 0.5, dtype=np.float32))
    else:
        np.save(path, np.full((1, 6, 8, 4), (128, 64, 32, 80), np.uint8))
    return path


def commit_upscale(target, directory):
    result = load_upscale_result(target.image, write_result(directory), directory, output_size=(8, 6))
    target.commit(result, prepare_undo=True)


@contextmanager
def image_edit_undo(operation, edit_context, directory):
    """Run the operator inside Blender's undo stack with a local AI result."""
    upscale = operation == Upscale
    path = write_result(directory, "upscale.npy" if upscale else "alpha.npy")

    def predict(name, parameters):
        yield 0.5, "Processing"
        return SimpleNamespace(file=lambda key: path)

    bpy.context.preferences.edit.use_global_undo = True
    with (
        patch.object(ImageEditTarget, "bind", return_value=ImageEditTarget.bind(edit_context)),
        patch(f"{operation.__module__}.model_job_parameters", side_effect=lambda model: {"model": model}),
        patch.object(runtime, "call", predict),
        patch.object(operation, "poll", classmethod(lambda cls, ctx: True)),
    ):
        bpy.utils.register_class(operation)
        try:
            bpy.ops.ed.undo_push(message="Before image processing")
            call = getattr(bpy.ops.anyimage, operation.bl_idname.split(".")[1])
            assert call("EXEC_DEFAULT", True) == {"FINISHED"}
            yield (8, 6) if upscale else (4, 3)
        finally:
            bpy.utils.unregister_class(operation)


def assert_image_actions(menu, context, *, bake=False):
    layout = Mock()
    with patch("anyimage.ai_ui.runtime.is_ready", return_value=True):
        menu.draw(SimpleNamespace(layout=layout), context)
    expected = ["anyimage.bake_mesh"] if bake else []
    expected.extend([
        "anyimage.remove_bg",
        "anyimage.upscale",
        "anyimage.set_color_ref",
        "anyimage.match_color_ref",
        "anyimage.open_ai_environment_settings",
    ])
    calls = layout.operator.call_args_list
    assert [call.args[0] for call in calls] == expected
    assert calls[expected.index("anyimage.upscale")].kwargs["text"] == "Upscale (8 × 6)"
    return layout


def image_job_state(operator, **values):
    """Run the operator's Python methods without registering a Blender RNA object."""
    class State(SimpleNamespace):
        def __getattr__(self, name):
            value = getattr(operator, name)
            return value.__get__(self) if hasattr(value, "__get__") else value

    return State(**values)


def finish_steps(steps):
    while True:
        try:
            next(steps)
        except StopIteration as done:
            return done.value


def next_call(steps):
    """Advance local work until the operator asks for server processing."""
    for step in steps:
        if getattr(step, "runtime", None) is runtime:
            return step
    raise AssertionError("Expected a server call")


def resume_job(steps, result):
    """Send the server result back and expose any remaining local progress."""
    try:
        progress = steps.send(result)
    except StopIteration as done:
        return done.value
    try:
        yield progress
        return (yield from steps)
    finally:
        steps.close()
