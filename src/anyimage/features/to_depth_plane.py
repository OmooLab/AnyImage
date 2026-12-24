"""Submit and apply geometry jobs shared by depth and relief conversion."""

from pathlib import Path
from tempfile import TemporaryDirectory

import bpy

from ..ai_preferences import configured_model
from ..common.ai import bind_geometry_conversion, invoke_ai_setup_if_needed
from ..common.animation import current_frame
from ..common.color_image import load_material_color, write_material_color
from ..common.depth_geometry import (
    camera_depth_values,
    depth_plane_limit_preset,
    depth_node_direction,
    depth_uniform_scale,
    fit_image_depth_direction,
    load_geometry_image,
    reference_and_median_depth,
)
from ..common.image import ImageFormat, image_base_name, image_empty_bounds, image_rgba, is_image_empty
from ..common.image_input import prepare_ai_input
from ..common.conversion import create_plane_object, validate_conversion
from ..common.image_target import prepare_image_undo, push_edit_undo
from ..common.jobs import submit_failed
from ..common.material import create_image_material
from ..common.viewport import configure_viewport_shading
from ..runtime import JobOperator, runtime

PLANE_NORMAL_SPACES = {"DEPTH": "OBJECT", "RELIEF": "TANGENT"}


def create_depth_plane_object(
    view_layer,
    source_object,
    material,
    depth_image,
    intrinsics,
    plane_type,
    *,
    image_size=None,
):
    group = {"DEPTH": "O Depth Plane", "RELIEF": "O Depth Relief"}[plane_type]
    bounds = image_empty_bounds(source_object, image_size)
    depth, valid = camera_depth_values(image_rgba(depth_image))
    values = depth[valid]
    model_reference, model_median = reference_and_median_depth(values)
    uniform_scale = depth_uniform_scale(bounds, depth_image.size, intrinsics, model_reference)
    inputs = [
        ("Subdivide", 6),
        ("Reference Depth", model_reference * uniform_scale),
        ("Uniform Scale", uniform_scale),
        ("Depth Image", depth_image),
    ]
    if plane_type == "DEPTH":
        limit = depth_plane_limit_preset(values, model_median, model_reference, uniform_scale)
        inputs.append(("Depth Limit", limit))
    else:
        depth_direction = depth_node_direction(
            fit_image_depth_direction(depth, valid, bounds, uniform_scale)
        )
        inputs.append(("Depth Direction", depth_direction))
    return create_plane_object(view_layer, source_object, material, bounds, group, inputs)


def to_depth_plane(source, *, on_done=None):
    """Return a Job replacing an Image Empty with a perspective depth mesh."""
    return _submit_depth_plane(source, "DEPTH", on_done)


def to_relief_plane(source, *, on_done=None):
    """Return a Job replacing an Image Empty with a raised relief mesh."""
    return _submit_depth_plane(source, "RELIEF", on_done)


def _submit_depth_plane(source, plane_type, on_done):
    try:
        inputs = bind_geometry_conversion(bpy.context, source)
    except Exception as error:
        return submit_failed(error, on_done)
    return runtime.submit(_depth_plane_job(plane_type, **inputs), on_done=on_done)


def _depth_plane_job(plane_type, *, scene, view_layer, source, scene_frame, compensation, parameters, max_input_size):
    with TemporaryDirectory(prefix="anyimage-input-", ignore_cleanup_errors=True) as folder:
        with current_frame(source, scene_frame) as image:
            rgba = image_rgba(image)
            directory = Path(folder)
            input_path = prepare_ai_input(
                image, rgba, path=directory / "input.npy", max_input_size=max_input_size,
            )
            color_format = ImageFormat.capture(image)
            color_path = write_material_color(directory / "color.exr", color_format, rgba, compensation)
            parameters.update(
                input=str(input_path), output_size=tuple(image.size), normal_space=PLANE_NORMAL_SPACES[plane_type],
            )

        del rgba
        result = yield from runtime.call("generate_depth_plane_geometry", parameters)
        validate_conversion(scene, view_layer, source)
        return create_plane(view_layer, source, result, color_path, color_format, plane_type)


def create_plane(view_layer, source_object, result, color_path, color_format, plane_type):
    normal_space = PLANE_NORMAL_SPACES[plane_type]
    prepare_image_undo(source_object.data)
    color_image = material = depth_image = normal_image = None
    try:
        name = image_base_name(source_object.data)
        color_image = load_material_color(color_path, name, color_format)
        depth_image = load_geometry_image(result.file("depth"), f"{name}_depth.exr", packed_alpha=True)
        normal_image = load_geometry_image(
            result.file(f"{normal_space.lower()}_normal"), f"{name}_normal.png",
        )
        material = create_image_material(
            color_image, material_name=name, normal_image=normal_image, normal_space=normal_space,
        )
        obj = create_depth_plane_object(
            view_layer, source_object, material, depth_image, result.value["intrinsics"], plane_type,
            image_size=color_image.size,
        )
    except Exception:
        if material is not None and material.users == 0:
            bpy.data.materials.remove(material, do_unlink=True)
        for image in (depth_image, normal_image, color_image):
            if image is not None and image.users == 0:
                bpy.data.images.remove(image, do_unlink=True)
        raise
    push_edit_undo(ToDepthPlane.bl_label if plane_type == "DEPTH" else ToReliefPlane.bl_label)
    return obj


class DepthPlaneJob(JobOperator):
    bl_options = {"REGISTER"}
    starting_message = "Preparing depth conversion"

    @classmethod
    def poll(cls, context):
        return is_image_empty(context.object) and runtime.can_submit()

    def invoke(self, context, event):
        setup = invoke_ai_setup_if_needed(self, configured_model("geometry_model"))
        return setup if setup is not None else self.execute(context)

    def bind(self, context):
        self._inputs = bind_geometry_conversion(context, context.object)
        self._preview_area = context.area

    def run(self):
        yield from _depth_plane_job(self.plane_type, **self._inputs)
        configure_viewport_shading(self._inputs["view_layer"], self._preview_area)
        return self.ready_message


class ToDepthPlane(DepthPlaneJob, bpy.types.Operator):
    bl_idname = "anyimage.to_depth_plane"
    bl_label = "Convert to Depth Plane"
    bl_description = (
        "Use AI-estimated depth to turn the image into a 3D surface "
        "that follows the source image's perspective."
    )
    plane_type = "DEPTH"
    ready_message = "Depth Plane is ready"


class ToReliefPlane(DepthPlaneJob, bpy.types.Operator):
    bl_idname = "anyimage.to_relief_plane"
    bl_label = "Convert to Relief"
    bl_description = "Use AI-estimated depth to create a raised relief on a flat base."
    plane_type = "RELIEF"
    ready_message = "Relief is ready"
