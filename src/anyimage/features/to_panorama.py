"""Convert a static panorama into a textured mesh and a matching World."""

from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

import bpy
import numpy as np

from ..ai_preferences import configured_model
from ..common.bake import BAKE_MARGIN, bake_context
from ..common.ai import bind_geometry_conversion, invoke_ai_setup_if_needed
from ..common.color_image import (
    load_material_color, material_highlight_threshold, write_material_color,
)
from ..common.depth_geometry import depth_data_name, load_geometry_image, normal_data_name
from ..common.animation import current_frame
from ..common.image import image_size, ImageFormat, image_base_name, image_pixels, image_rgba, is_image_empty
from ..common.image_input import prepare_ai_input
from ..common.image_target import prepare_image_undo, push_edit_undo
from ..common.jobs import submit_failed
from ..common.material import create_image_material
from ..common.node import load_node_group, set_modifier_input
from ..common.conversion import finalize_object_result, validate_conversion
from ..common.panorama import create_panorama_world, panorama_crop_bounds, report_panorama_crop
from ..common.viewport import apply_material_preview
from ..runtime import JobOperator, runtime


def bake_panorama_normal(view_layer, obj, normal, depth):
    """Combine a terrain-only bake and the generated sky in one packed image."""
    width, height = normal.size
    if tuple(depth.size) != (width, height):
        raise ValueError("Panorama depth and normal dimensions do not match")
    with ExitStack() as cleanup:
        image = bpy.data.images.new("Terrain normal bake", width=width, height=height, alpha=False)
        cleanup.callback(bpy.data.images.remove, image)
        image.colorspace_settings.name = "Non-Color"

        view_layer.update()
        mesh = obj.evaluated_get(view_layer.depsgraph).data.copy()
        cleanup.callback(bpy.data.meshes.remove, mesh)
        uv = mesh.uv_layers.get("UVMap")
        if uv is None:
            raise ValueError("The evaluated panorama mesh is missing UVMap")
        mesh.uv_layers.active = uv
        uv.active_render = True
        bake_material = bpy.data.materials.new("Terrain normal bake")
        cleanup.callback(bpy.data.materials.remove, bake_material, do_unlink=True)
        bake_material.use_nodes = True
        nodes, links = bake_material.node_tree.nodes, bake_material.node_tree.links
        nodes.clear()
        normal_texture = nodes.new("ShaderNodeTexImage")
        normal_texture.image = normal
        normal_texture.extension = "REPEAT"
        normal_map = nodes.new("ShaderNodeNormalMap")
        normal_map.space = "OBJECT"
        links.new(normal_texture.outputs["Color"], normal_map.inputs["Color"])
        # Alpha blends the mesh normal (0) with the predicted normal (1).
        links.new(normal_texture.outputs["Alpha"], normal_map.inputs["Strength"])
        local = nodes.new("ShaderNodeVectorTransform")
        local.vector_type = "NORMAL"
        local.convert_from = "WORLD"
        local.convert_to = "OBJECT"
        links.new(normal_map.outputs["Normal"], local.inputs["Vector"])
        encode = nodes.new("ShaderNodeVectorMath")
        encode.operation = "MULTIPLY_ADD"
        encode.inputs[1].default_value = (.5, .5, .5)
        encode.inputs[2].default_value = (.5, .5, .5)
        links.new(local.outputs["Vector"], encode.inputs[0])
        emission = nodes.new("ShaderNodeEmission")
        links.new(encode.outputs["Vector"], emission.inputs["Color"])
        output = nodes.new("ShaderNodeOutputMaterial")
        links.new(emission.outputs[0], output.inputs["Surface"])
        target = nodes.new("ShaderNodeTexImage")
        target.image = image
        nodes.active = target

        with bake_context(mesh, bake_material, obj.matrix_world):
            result = bpy.ops.object.bake(type="EMIT", uv_layer=uv.name,
                                         use_selected_to_active=False, margin=BAKE_MARGIN, margin_type="EXTEND")
        if result != {"FINISHED"}:
            raise RuntimeError("Panorama normal baking was cancelled")

        baked = image_pixels(image).reshape(-1, 4)

    generated = image_pixels(normal).reshape(-1, 4)
    terrain = image_pixels(depth).reshape(-1, 4)[:, 3] >= 0.9
    # Black is unfilled bake output. An encoded unit normal cannot be black.
    usable = terrain & baked[:, :3].any(axis=1)
    np.copyto(generated, baked, where=usable[:, None])
    generated[:, 3] = 1.0
    normal.pixels.foreach_set(generated.ravel())
    normal.update()
    normal.pack()


def to_panorama(source, *, on_done=None):
    """Return a Job replacing an Image Empty with a panorama mesh and setting the matching World."""
    try:
        inputs = bind_geometry_conversion(bpy.context, source)
    except Exception as error:
        return submit_failed(error, on_done)
    return runtime.submit(_panorama_job(**inputs), on_done=on_done)


def _panorama_job(*, scene, view_layer, source, scene_frame, compensation, parameters, max_input_size, operator=None):
    with TemporaryDirectory(prefix="anyimage-input-", ignore_cleanup_errors=True) as folder:
        with current_frame(source, scene_frame) as image:
            size = image_size(image)
            bounds = panorama_crop_bounds(*size)
            if operator is not None:
                report_panorama_crop(operator, size, bounds)
            rgba = image_rgba(image)
            directory = Path(folder)
            input_path = prepare_ai_input(
                image, rgba, bounds=bounds,
                path=directory / "input.npy", max_input_size=max_input_size, panorama=True,
            )
            color_format = ImageFormat.capture(image)
            left, top, right, bottom = bounds
            highlight_threshold = None
            if (right - left, bottom - top) != tuple(image.size):
                highlight_threshold = material_highlight_threshold(image, rgba, compensation, panorama=True)
            color_path = write_material_color(directory / "color", color_format, rgba[top:bottom, left:right], compensation)
            parameters["input"] = str(input_path)

        del rgba
        result = yield from runtime.call("generate_panorama_geometry", parameters)
        validate_conversion(scene, view_layer, source)
        return create_panorama(scene, view_layer, source, result, color_path, color_format, highlight_threshold)


def create_panorama(scene, view_layer, source, result, color_path, color_format, highlight_threshold):
    view_layer.update()
    prepare_image_undo(source.data)
    color = depth = normal = material = mesh = obj = world = None
    previous_world = scene.world
    try:
        depth = load_geometry_image(result.file("depth"), depth_data_name(source), packed_alpha=True)
        width, height = depth.size
        if height <= 0 or width != 2 * height:
            raise ValueError("Panorama depth texture must have a 2:1 aspect ratio")
        name = image_base_name(source.data)
        color = load_material_color(color_path, name, color_format)
        group = load_node_group("O Depth Panorama")
        normal = load_geometry_image(
            result.file("object_normal"), normal_data_name(source), packed_alpha=True, pack=False,
        )
        material = create_image_material(
            color, material_name=name, highlight_threshold=highlight_threshold,
            normal_image=normal, normal_space="OBJECT",
            texture_extension="REPEAT", emission_strength=1.0, panorama=True,
        )
        material.use_backface_culling = True
        material.use_backface_culling_shadow = True
        mesh = bpy.data.meshes.new(source.name)
        mesh.from_pydata([(0, 0, 0)], [], [], shade_flat=False)
        mesh.materials.append(material)
        obj = bpy.data.objects.new(source.name, mesh)
        obj.location = source.matrix_world.translation
        obj.scale = source.matrix_world.to_scale()
        obj.visible_shadow = False
        obj["o_image_object"] = True
        modifier = obj.modifiers.new(group.name, "NODES")
        modifier.node_group = group
        modifier.show_group_selector = False
        for name, value in (
            ("Subdivide", 6), ("Depth Image", depth),
            ("Depth Mask", True), ("Depth Split", 0.01),
        ):
            set_modifier_input(modifier, name, value)
        set_modifier_input(modifier, "Horizon Bend", 0.0)
        obj.update_tag(refresh={"DATA"})
        # Evaluate the mesh even when the source collections are excluded from the view layer.
        scene.collection.objects.link(obj)
        bake_panorama_normal(view_layer, obj, normal, depth)
        scene.collection.objects.unlink(obj)
        set_modifier_input(modifier, "Horizon Bend", -0.1)
        obj.update_tag(refresh={"DATA"})
        world = create_panorama_world(source.data, color, panorama_object=obj)
        scene.world = world
        finalize_object_result(view_layer, source, obj)
    except Exception:
        if world is not None:
            scene.world = previous_world
            bpy.data.worlds.remove(world, do_unlink=True)
        if obj is not None:
            bpy.data.objects.remove(obj, do_unlink=True)
        if mesh is not None and mesh.users == 0:
            bpy.data.meshes.remove(mesh)
        if material is not None and material.users == 0:
            bpy.data.materials.remove(material, do_unlink=True)
        for image in (depth, normal, color):
            if image is not None and image.users == 0:
                bpy.data.images.remove(image, do_unlink=True)
        raise
    push_edit_undo(ToPanorama.bl_label)
    apply_material_preview(view_layer, use_scene_world=True)
    return obj


class ToPanorama(JobOperator, bpy.types.Operator):
    bl_idname = "anyimage.to_panorama"
    bl_label = "Convert to Panorama"
    bl_description = "Turn a still panoramic image into a surrounding 3D surface using AI-estimated depth."
    bl_options = {"REGISTER"}

    starting_message = "Preparing panorama conversion"

    @classmethod
    def poll(cls, context):
        return is_image_empty(context.object) and runtime.can_submit()

    def invoke(self, context, event):
        setup = invoke_ai_setup_if_needed(self, configured_model("geometry_model"))
        return setup if setup is not None else self.execute(context)

    def bind(self, context):
        self._inputs = bind_geometry_conversion(context, context.object)

    def run(self):
        yield from _panorama_job(**self._inputs, operator=self)
        return "Panorama is ready"
