"""Submit and apply geometry jobs shared by depth and relief conversion."""

from pathlib import Path
from tempfile import TemporaryDirectory

import bpy

from ..ai_preferences import configured_max_ai_input_size
from ..common.ai import geometry_job_parameters, invoke_ai_setup_if_needed
from ..common.animation import current_frame
from ..common.color_image import load_material_color, write_material_color
from ..common.depth_geometry import (
    camera_depth_values,
    depth_data_name, normal_data_name, load_geometry_image,
    depth_plane_limit_preset,
    depth_node_direction,
    depth_uniform_scale,
    fit_image_depth_direction,
    reference_and_median_depth,
)
from ..common.image import ImageFormat, image_base_name, image_empty_bounds, image_rgba, is_image_empty
from ..common.image_input import prepare_ai_input
from ..common.conversion import conversion_source, create_plane_object
from ..common.image_target import prepare_image_undo, push_edit_undo
from ..common.material import create_image_material
from ..common.viewport import apply_material_preview
from ..runtime import JobOperator


def create_depth_plane_object(
    context,
    source_object,
    subdivisions,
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
        ("Subdivide", max(0, min(8, int(subdivisions)))),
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
    return create_plane_object(context, source_object, material, bounds, group, inputs)


class DepthPlaneJob(JobOperator):
    bl_options = {"REGISTER"}
    job_type = "generate_depth_plane_geometry"
    starting_message = "Preparing depth conversion"
    _temporary = None

    @classmethod
    def poll(cls, context):
        from ..runtime import runtime

        return is_image_empty(context.object) and runtime.can_submit()

    def execute(self, context):
        source = context.object
        setup = invoke_ai_setup_if_needed(self)
        if setup is not None:
            return setup
        self._scene = context.scene
        self._source_object = source
        self._source_image = source.data
        return super().execute(context)

    def request(self, context):
        parameters = geometry_job_parameters(context)
        with current_frame(self._source_object) as image:
            rgba = image_rgba(image)
            self._temporary = TemporaryDirectory(prefix="anyimage-input-", ignore_cleanup_errors=True)
            directory = Path(self._temporary.name)
            input_path = prepare_ai_input(
                image, rgba, path=directory / "input.npy", max_input_size=configured_max_ai_input_size(context),
            )
            self._color_format = ImageFormat.capture(image)
            self._color_path = write_material_color(directory / "color.exr", self._color_format, rgba)
            return {
                **parameters,
                "input": str(input_path),
                "output_size": tuple(image.size),
                "plane_type": self.plane_type,
            }

    def response(self, context, result):
        plane_type = self.plane_type
        normal_space = {"DEPTH": "OBJECT", "RELIEF": "TANGENT"}[plane_type]
        source_object = conversion_source(self, context.scene)
        prepare_image_undo(source_object.data)
        color_image = material = depth_image = normal_image = None
        try:
            name = image_base_name(source_object.data)
            color_image = load_material_color(self._color_path, name, self._color_format)
            depth_image = load_geometry_image(result.file("depth"), depth_data_name(source_object), packed_alpha=True)
            normal_image = load_geometry_image(
                result.file(f"{normal_space.lower()}_normal"), normal_data_name(source_object),
            )
            material = create_image_material(
                color_image, material_name=name, normal_image=normal_image, normal_space=normal_space,
            )
            create_depth_plane_object(
                context, source_object, 6, material,
                depth_image, result.value["intrinsics"], plane_type, image_size=color_image.size,
            )
        except Exception:
            if material is not None and material.users == 0:
                bpy.data.materials.remove(material, do_unlink=True)
            for image in (depth_image, normal_image, color_image):
                if image is not None and image.users == 0:
                    bpy.data.images.remove(image, do_unlink=True)
            raise
        push_edit_undo(self.bl_label)
        apply_material_preview(context)
        return self.ready_message

    def cleanup(self):
        if self._temporary is not None:
            self._temporary.cleanup()
            self._temporary = None
        self._scene = self._source_object = self._source_image = None


class ConvertToDepthPlane(DepthPlaneJob, bpy.types.Operator):
    bl_idname = "anyimage.convert_to_depth_plane"
    bl_label = "Convert to Depth Plane"
    bl_description = (
        "Use AI-estimated depth to turn the image into a 3D surface "
        "that follows the source image's perspective."
    )
    plane_type = "DEPTH"
    ready_message = "Depth Plane is ready"


class ConvertToReliefPlane(DepthPlaneJob, bpy.types.Operator):
    bl_idname = "anyimage.convert_to_relief_plane"
    bl_label = "Convert to Relief"
    bl_description = "Use AI-estimated depth to create a raised relief on a flat base."
    plane_type = "RELIEF"
    ready_message = "Relief is ready"
