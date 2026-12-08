import bpy

from ..common.animation import animation_needs_save, animation_source, media_frames, result_playback, sequence_output, sequence_path
from ..common.frame_progress import FrameProgress
from ..common.image import image_empty_bounds, is_animated_image, is_image_empty
from ..common.material import create_image_material
from ..common.color_image import create_plane_color, load_material_color, write_material_color
from ..common.image_plane import IMAGE_PLANE_NODE_GROUP_NAME, build_image_plane_matrix, create_image_plane_mesh
from ..common.node import load_node_group
from ..common.object import finalize_object_result
from ..common.viewport import apply_material_preview


def create_plane_object(context, source_object, material, size):
    """Create a rectangular image object and replace its source Empty."""
    source_name = source_object.name
    bounds = image_empty_bounds(source_object, size)
    mesh = create_image_plane_mesh(source_name, bounds)
    plane = None
    try:
        for polygon in mesh.polygons:
            polygon.use_smooth = True
        mesh.materials.append(material)
        plane = bpy.data.objects.new(source_name, mesh)
        context.collection.objects.link(plane)
        plane.matrix_world = build_image_plane_matrix(source_object.matrix_world, bounds)
        plane["o_image_object"] = True
        group = load_node_group(IMAGE_PLANE_NODE_GROUP_NAME)
        modifier = plane.modifiers.new(name=group.name, type="NODES")
        modifier.node_group = group
        modifier.show_group_selector = False
        return finalize_object_result(context, source_object, plane)
    except Exception:
        if plane is not None:
            bpy.data.objects.remove(plane, do_unlink=True)
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)
        raise


def convert_plane(context, owner, image, size, timing=None):
    material = None
    try:
        material = create_image_material(
            owner.data, image, color_is_full_source=True, scene=context.scene, timing=timing,
        )
        create_plane_object(context, owner, material, size)
    except BaseException:
        if material is not None and material.users == 0:
            bpy.data.materials.remove(material, do_unlink=True)
        bpy.data.images.remove(image, do_unlink=True)
        raise


def convert_plane_sequence(context, owner, source):
    project = bpy.data.filepath
    original = owner.data
    with sequence_output(source, "plane", extension="exr") as directory:
        for index, rgba in enumerate(media_frames(source)):
            path = sequence_path(directory, source, index, "exr")
            write_material_color(path, source["format"], rgba)
            yield
        first = sequence_path(directory, source, 0, "exr")
        if context.object != owner or owner.data != original or bpy.data.filepath != project:
            raise ValueError("The source media or playback settings changed")
        timing = result_playback(owner, source)
        image = load_material_color(first, source["name"], source["format"], sequence=True)
        convert_plane(context, owner, image, source["size"], timing)
    apply_material_preview(context)


class ConvertToPlane(bpy.types.Operator):
    bl_idname = "anyimage.convert_to_plane"
    bl_label = "Convert to Plane"
    bl_description = "Convert the complete Image Empty into a rectangular plane"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return is_image_empty(context.object)

    _progress = None

    def execute(self, context):
        owner = context.object
        try:
            if animation_needs_save(self, owner.data):
                return {"CANCELLED"}
            if not is_animated_image(owner.data):
                convert_plane(context, owner, create_plane_color(owner.data), owner.data.size)
                apply_material_preview(context)
                return {"FINISHED"}
            source = animation_source(owner.data, owner)
            frames = convert_plane_sequence(context, owner, source)
            return FrameProgress(frames, source["count"], "Converting to Plane").start(self, context)
        except (ValueError, OSError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}

    def modal(self, context, event):
        return self._progress.modal(self, event)

    def cancel(self, context):
        if self._progress is not None:
            self._progress.close()
            self._progress = None
