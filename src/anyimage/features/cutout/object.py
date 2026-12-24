"""Create Blender data for a Cutout Shape."""

from dataclasses import dataclass

import bpy

from ...common.color_image import (
    color_compensation, create_crop_color_image, material_highlight_threshold,
)
from ...common.image import ImageFormat, crop_plane_bounds, image_base_name, image_empty_bounds
from ...common.depth_geometry import (
    camera_depth_values,
    depth_limit_preset,
    depth_node_direction,
    depth_uniform_scale,
    fit_symmetry_depth_direction,
    reference_and_median_depth,
)
from ...common.conversion import activate_conversion_result, build_image_plane_matrix
from ...common.image_target import push_edit_undo
from ...common.material import create_image_material
from ...common.node import load_node_group, set_modifier_input
from ...preferences import (
    addon_preferences, configured_cutout_boundary_padding, configured_min_cutout_relative_edge_length,
)
from .geometry import (
    build_reference_mask,
    build_cutout_shape,
    CUTOUT_ALPHA_THRESHOLD,
)
from .shape import BALLOON_ATTRIBUTE_NAME, CUTOUT_NODE_GROUP_NAMES, DEPTH_CUTOUT_SHAPES
from .boundary_padding import pad_cutout_images


@dataclass(frozen=True)
class CutoutTarget:
    """Bind placement and tool settings independently of the source pixels."""

    scene: object
    view_layer: object
    collection: object
    matrix_world: object
    empty_display_size: float
    empty_image_offset: tuple[float, float]
    scene_frame: int
    compensation: tuple[str, float]
    boundary_padding: float
    min_relative_edge_length: float
    balloon_algorithm: str

    def crop_bounds(self, bounds, size):
        """Place the current frame using the Empty's submitted size and offset."""
        return crop_plane_bounds(image_empty_bounds(self, size), bounds, size)

    def require_collection(self):
        root = self.scene.collection
        if self.collection != root and self.collection not in root.children_recursive:
            raise RuntimeError("The cutout collection is no longer available")
        return self.collection

    @classmethod
    def bind(cls, context, source):
        context.view_layer.update()
        return cls(
            scene=context.scene, view_layer=context.view_layer, collection=context.collection,
            matrix_world=source.matrix_world.copy(), scene_frame=context.scene.frame_current,
            empty_display_size=source.empty_display_size, empty_image_offset=tuple(source.empty_image_offset),
            compensation=color_compensation(context.scene),
            boundary_padding=configured_cutout_boundary_padding(context),
            min_relative_edge_length=configured_min_cutout_relative_edge_length(context),
            balloon_algorithm=getattr(addon_preferences(context), "balloon_profile_algorithm", "POISSON"),
        )


@dataclass(frozen=True)
class CutoutSource:
    """Source values needed to create a cutout after the original is gone."""

    name: str
    session_uid: int
    image_name: str
    bounds: tuple
    rgba: object
    image_format: ImageFormat
    highlight_threshold: float

    @classmethod
    def capture(cls, source, bounds, rgba, target):
        image = source.data
        fmt = ImageFormat.capture(image)
        threshold = material_highlight_threshold(image, rgba, target.compensation)
        left, top, right, bottom = bounds
        local_bounds = target.crop_bounds(bounds, rgba.shape[1::-1])
        return cls(source.name, source.session_uid, image_base_name(image), local_bounds,
                   rgba[top:bottom, left:right].copy(), fmt, threshold)


def populate_cutout_mesh(mesh, base_shape, material):
    import numpy as np

    mesh.from_pydata(base_shape.vertices.tolist(), [], base_shape.faces, shade_flat=False)
    uv_layer = mesh.uv_layers.new(name="UVMap")
    loop_vertices = np.empty(len(mesh.loops), dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", loop_vertices)
    loop_uv = np.asarray(base_shape.uv, dtype=np.float32)[loop_vertices]
    uv_layer.data.foreach_set("uv", loop_uv.ravel())
    balloon = mesh.attributes.new(name=BALLOON_ATTRIBUTE_NAME, type="FLOAT", domain="POINT")
    balloon.data.foreach_set("value", np.asarray(base_shape.balloon, dtype=np.float32))
    mesh.materials.append(material)
    mesh.update()


def create_cutout_modifier(obj, shape, mode):
    group_key = "DEPTH_SOLID" if shape == "DEPTH_SYMMETRY" else shape
    group = load_node_group(CUTOUT_NODE_GROUP_NAMES[group_key])
    modifier = obj.modifiers.new(name=group.name, type="NODES")
    modifier.node_group = group
    modifier.show_group_selector = False
    set_modifier_input(
        modifier, "Thickness", 0.0 if shape == "FLAT" else 1.0,
        subtype="NONE" if shape in DEPTH_CUTOUT_SHAPES else None,
    )
    if mode == "SHELL":
        set_modifier_input(modifier, "Mode", 1)
        if shape == "SOLID":
            set_modifier_input(modifier, "Thickness", 0.5, subtype="DISTANCE")
    return modifier


def create_shape_object(
    target,
    source,
    shape,
    base_shape,
    *,
    reference_mask,
    depth_image,
    intrinsics,
    normal_image,
    mode,
):
    from mathutils import Matrix

    depth_pixels = pad_cutout_images(
        source.rgba, depth_image, intrinsics, base_shape.mask, target.boundary_padding,
    )
    color_image = create_crop_color_image(source.image_name, source.image_format, source.rgba, target.compensation)
    material = None
    mesh = None
    mesh_object = None
    try:
        material = create_image_material(
            color_image, material_name=source.image_name, highlight_threshold=source.highlight_threshold,
            normal_image=normal_image, normal_space="OBJECT",
        )
        mesh = bpy.data.meshes.new(source.name)
        populate_cutout_mesh(mesh, base_shape, material)
        mesh_object = bpy.data.objects.new(source.name, mesh)
        target.collection.objects.link(mesh_object)
        mesh_object.matrix_world = build_image_plane_matrix(target.matrix_world, source.bounds)
        mesh_object["o_image_object"] = True
        modifier = create_cutout_modifier(mesh_object, shape, mode)

        if reference_mask is not None:
            depth, valid = camera_depth_values(depth_pixels)
            model_reference, model_median = reference_and_median_depth(depth[valid & reference_mask])
            uniform_scale = depth_uniform_scale(source.bounds, depth_image.size, intrinsics, model_reference)
            depth_limit = depth_limit_preset(model_median, model_reference, uniform_scale)
            set_modifier_input(modifier, "Depth Scale", 1.0)
            set_modifier_input(modifier, "Uniform Scale", uniform_scale)
            set_modifier_input(modifier, "Reference Depth", model_reference * uniform_scale)
            set_modifier_input(modifier, "Depth Limit", depth_limit)
            set_modifier_input(modifier, "Depth Image", depth_image)

            if shape == "DEPTH_SYMMETRY":
                direction = fit_symmetry_depth_direction(
                    depth, valid, base_shape.vertices, base_shape.uv, uniform_scale,
                )
                mesh_object.matrix_world = mesh_object.matrix_world @ Matrix.Rotation(
                    -1.5707963267948966, 4, "Z"
                )
                set_modifier_input(modifier, "Front Inflation", 0.0)
                symmetry_group = load_node_group(CUTOUT_NODE_GROUP_NAMES[shape])
                symmetry = mesh_object.modifiers.new(name=symmetry_group.name, type="NODES")
                symmetry.node_group = symmetry_group
                symmetry.show_group_selector = False
                set_modifier_input(symmetry, "Direction", depth_node_direction(direction))
        activate_conversion_result(target.view_layer, source.session_uid, mesh_object)
        return mesh_object
    except Exception:
        if mesh_object is not None:
            bpy.data.objects.remove(mesh_object, do_unlink=True)
        if mesh is not None and mesh.users == 0:
            bpy.data.meshes.remove(mesh)
        if material is not None and material.users == 0:
            bpy.data.materials.remove(material)
        raise
    finally:
        if color_image.users == 0:
            bpy.data.images.remove(color_image)


def create_cutout_shape(
    target,
    source,
    shape,
    edge_length,
    selection,
    *,
    alpha_threshold=CUTOUT_ALPHA_THRESHOLD,
    fine_outline=False,
    depth_image=None,
    intrinsics=None,
    normal_image=None,
    mode="BALLOON",
):
    """Return the new object and an optional notice about adjusted edge length."""
    target.require_collection()
    base_shape, effective_length = build_cutout_shape(
        target, edge_length, selection.values, source.bounds, alpha_threshold, fine_outline,
    )
    length_info = None
    if effective_length > edge_length * (1 + 1e-6):
        units = target.scene.unit_settings
        label = bpy.utils.units.to_string(
            units.system if units.system != "NONE" else "METRIC",
            "LENGTH", effective_length * units.scale_length, precision=4,
        )
        length_info = bpy.app.translations.pgettext_rpt("Effective Edge Length: {length}").format(length=label)

    reference_mask = None
    if shape in DEPTH_CUTOUT_SHAPES:
        if depth_image is None or intrinsics is None:
            raise ValueError("Depth Shape requires a Depth texture and camera intrinsics")
        reference_mask = build_reference_mask(selection.values, depth_image.size, alpha_threshold)
    result = create_shape_object(
        target, source, shape, base_shape, reference_mask=reference_mask,
        depth_image=depth_image, intrinsics=intrinsics, normal_image=normal_image, mode=mode,
    )
    push_edit_undo(f"Convert to {shape.replace('_', ' ').title()}")
    return result, length_info
