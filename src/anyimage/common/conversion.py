"""Validate conversion sources and replace them with result objects."""

import bpy

from .image import is_image_empty
from .node import load_node_group, set_modifier_input


IMAGE_PLANE_NODE_GROUP_NAME = "O Plane"


def require_single_scene(source):
    """Prevent replacing or removing an object used in another scene."""
    if len(source.users_scene) > 1:
        raise ValueError(f"'{source.name}' is shared by multiple scenes. Make a copy in this scene first.")


def validate_conversion(context, source):
    """Validate the target before a conversion replaces the Empty."""
    if not is_image_empty(source) or not source.is_editable or context.scene.objects.get(source.name) != source:
        raise ValueError("Conversion requires an editable Image Empty in the current scene")
    require_single_scene(source)
    context.view_layer.update()


def build_image_plane_matrix(matrix_world, bounds):
    from mathutils import Matrix

    x_min, x_max, y_min, y_max = bounds
    center = ((x_min + x_max) * 0.5, (y_min + y_max) * 0.5, 0.0)
    plane_to_empty = Matrix((
        (1, 0, 0, 0),
        (0, 0, 1, 0),
        (0, -1, 0, 0),
        (0, 0, 0, 1),
    ))
    return matrix_world @ Matrix.Translation(center) @ plane_to_empty


def create_image_plane_mesh(name, bounds):
    x_min, x_max, y_min, y_max = bounds
    if x_max <= x_min or y_max <= y_min:
        raise ValueError("The plane has invalid dimensions")

    half_width = (x_max - x_min) * 0.5
    half_height = (y_max - y_min) * 0.5

    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(
        (
            (-half_width, 0.0, -half_height),
            (half_width, 0.0, -half_height),
            (half_width, 0.0, half_height),
            (-half_width, 0.0, half_height),
        ),
        (),
        ((0, 1, 2, 3),),
        shade_flat=False,
    )
    mesh.update()
    uv_layer = mesh.uv_layers.new(name="UVMap")
    for loop, uv in zip(
        mesh.loops,
        ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)),
    ):
        uv_layer.data[loop.index].uv = uv
    return mesh


def conversion_source(source, image, scene=None):
    """Return the original Empty if it still holds the submitted image."""
    try:
        if is_image_empty(source) and source.data == image:
            if scene is not None:
                if scene != bpy.context.scene or scene.objects.get(source.name) != source:
                    raise RuntimeError("The conversion source is no longer in this scene")
                require_single_scene(source)
            return source
    except ReferenceError:
        pass
    raise RuntimeError("The conversion source image has changed")


def activate_conversion_result(context, source_uid, result_object):
    """Keep another object active if the user switched during processing."""
    active = context.view_layer.objects.active
    if active is not None and active.session_uid != source_uid:
        return
    if result_object.name not in context.view_layer.objects:
        return
    for selected in context.selected_objects:
        selected.select_set(False)
    result_object.select_set(True)
    context.view_layer.objects.active = result_object


def finalize_object_result(context, source_object, result_object):
    """Replace the original Empty with the completed object."""
    source_name = source_object.name
    for collection in source_object.users_collection:
        collection.objects.link(result_object)
    activate_conversion_result(context, source_object.session_uid, result_object)
    bpy.data.objects.remove(source_object, do_unlink=True)
    result_object.name = source_name
    return result_object


def create_plane_object(context, source_object, material, bounds, group_name=IMAGE_PLANE_NODE_GROUP_NAME, inputs=()):
    """Replace an Image Empty with a plane driven by the selected node group."""
    source_name = source_object.name
    group = load_node_group(group_name)
    mesh = create_image_plane_mesh(source_name, bounds)
    plane = None
    try:
        mesh.materials.append(material)
        plane = bpy.data.objects.new(source_name, mesh)
        plane.matrix_world = build_image_plane_matrix(source_object.matrix_world, bounds)
        plane["o_image_object"] = True
        modifier = plane.modifiers.new(name=group.name, type="NODES")
        modifier.node_group = group
        modifier.show_group_selector = False
        for name, value in inputs:
            set_modifier_input(modifier, name, value)
        return finalize_object_result(context, source_object, plane)
    except Exception:
        if plane is not None:
            bpy.data.objects.remove(plane, do_unlink=True)
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)
        raise
