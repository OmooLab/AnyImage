from types import SimpleNamespace

import bpy
import numpy as np
import pytest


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
            **dict(type="NODE_EDITOR", tree_type="ShaderNodeTree", shader_type="OBJECT",
                   edit_tree=node.id_data, id=bpy.data.materials["Texture material"], **space_options),
        ),
        object=None,
        scene=SimpleNamespace(anyimage_settings=SimpleNamespace()),
    )


def write_result(directory, filename="upscale.npy"):
    path = directory / filename
    if filename == "alpha.npy":
        np.save(path, np.full((1, 3, 4), 0.5, dtype=np.float32))
    else:
        np.save(path, np.full((1, 6, 8, 4), (128, 64, 32, 80), np.uint8))
    return path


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
