"""Generate a textured Cutout mesh with the Tripo API."""

from dataclasses import dataclass
from math import pi
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

import bpy
import numpy as np
from blendjob import HTTPError

from ...common.color_image import create_crop_color_image, linear_color_rgba, save_color_png
from ...common.color_space import linear_rgb_to_srgb
from ...common.conversion import activate_conversion_result, build_image_plane_matrix
from ...common.depth_geometry import load_geometry_image
from ...common.image import ImageFormat, byte_pixels, image_base_name, image_rgba
from ...common.image_input import limited_image_size, resize_ai_input
from ...common.image_target import push_edit_undo
from ...common.material import create_image_material, create_image_shader, create_image_texture
from ...common.selection import ImageEditWarning, visible_pixel_bounds
from ...runtime import require_online_access, runtime
from .operators import read_image_selection


@dataclass(frozen=True)
class TripoModel:
    label: str
    version: str
    enum_value: int
    credits: int
    supports_smart_low_poly: bool = False


SMART_LOW_POLY_CREDITS = 10
TRIPO_MODELS = {
    "TRIPO_H31": TripoModel("Tripo H3.1", "v3.1-20260211", enum_value=-2, credits=30, supports_smart_low_poly=True),
    "TRIPO_H35": TripoModel("Tripo H3.5", "v3.5-20261108", enum_value=-3, credits=40),
}
TRIPO_MODEL_ITEMS = tuple(
    (key, model.label, "Generate textured models from Cutout selections using the paid Tripo API", model.enum_value)
    for key, model in TRIPO_MODELS.items()
)


def tripo_options(settings, model):
    """Capture the selected model and its supported options before queuing."""
    return dict(
        model=model, pbr=settings.cutout_tripo_pbr, delight=settings.cutout_tripo_delight,
        smart_low_poly=TRIPO_MODELS[model].supports_smart_low_poly and settings.cutout_tripo_smart_low_poly,
    )


def save_tripo_selection(source, path, target, destination):
    """Preserve partial opacity and clear fully transparent pixels before upload."""
    rgba, selection = read_image_selection(source, path, alpha_threshold=0, scene_frame=target.scene_frame)
    left, top, right, bottom = visible_pixel_bounds(selection.values > 0)
    x, y = selection.bounds[:2]
    bounds = (x + left, y + top, x + right, y + bottom)
    crop = rgba[y + top:y + bottom, x + left:x + right]
    if source.data.is_float:
        crop = linear_color_rgba(source.data, crop)
        crop[..., :3] = linear_rgb_to_srgb(crop[..., :3])
    else:
        crop = crop.copy()
    crop[..., 3] = selection.values[top:bottom, left:right]
    size = limited_image_size(crop.shape[1::-1], 2048)
    if size != crop.shape[1::-1]:
        crop[crop[..., 3] == 0] = 0
        crop = resize_ai_input(crop, size)
    pixels = byte_pixels(crop)
    if not pixels[..., 3].any():
        raise ImageEditWarning("The Cutout selection contains no visible image pixels")
    pixels[pixels[..., 3] == 0] = 0
    save_color_png(pixels, destination)
    return target.crop_bounds(bounds, rgba.shape[1::-1])


def tripo_error(response, key):
    """Explain HTTP, API and task failures without exposing credentials or HTML."""
    status = None
    if isinstance(response, HTTPError):
        status = response.status
        try:
            response = response.json()
        except ValueError:
            response = {"message": response.body.decode("utf-8", errors="replace")}
    if not isinstance(response, dict):
        response = {}

    code = response.get("error_code") or response.get("code")
    translate = bpy.app.translations.pgettext_iface
    if status == 401 or code in (2, 1002):
        return translate("Tripo authentication failed. Check the API key in Any Image preferences under Cutout")
    if code == 2010:
        return translate("Insufficient Tripo credits. Top up your Tripo account")
    if code == 2000:
        return translate("Tripo concurrency limit reached. Wait for a task to finish")
    if status == 429 or code == 1007:
        return translate("Too many Tripo requests. Try again later")
    message = str(response.get("error_message") or response.get("message") or "").strip()
    if not message or message.startswith("<"):
        message = str(response.get("status") or "")
    label = f"Tripo HTTP {status}" if status else "Tripo"
    if isinstance(code, int) and code:
        label += f" ({code})"
    message = message.replace(key, "***")[:500]
    return f"{label}: {message}" if message else label


def tripo_request(method, path, key, **options):
    try:
        response = yield from runtime.request(
            method, f"https://openapi.tripo3d.ai/v3/{path}",
            headers={"Authorization": f"Bearer {key}"}, timeout=120, **options,
        )
    except HTTPError as error:
        raise RuntimeError(tripo_error(error, key)) from error
    if response["code"] != 0:
        raise RuntimeError(tripo_error(response, key))
    return response["data"]


def download_tripo_model(task_id, key, destination):
    """Poll an existing task and download its signed URL without credentials."""
    deadline = monotonic() + 1200
    while monotonic() < deadline:
        yield from runtime.sleep(2)
        task = yield from tripo_request("GET", f"tasks/{task_id}", key)
        if task["status"] == "success":
            yield 0.85, "Downloading Tripo model"
            return (yield from runtime.request(
                "GET", task["output"]["model_url"], output=destination, timeout=600,
            ))
        if task["status"] not in {"queued", "running"}:
            raise RuntimeError(tripo_error(task, key))
        yield 0.1 + 0.007 * (task.get("progress") or 0), "Generating Tripo model"
    raise TimeoutError("Timed out waiting for the model")


def generate_tripo_model(target, source, path, *, key, model, pbr, delight, smart_low_poly):
    """Submit one paid task and place its textured mesh at the bound selection."""
    require_online_access()
    target.require_collection()
    if not hasattr(bpy.types, "IMPORT_SCENE_OT_gltf"):
        raise RuntimeError("Enable the Blender glTF 2.0 importer before using Tripo")
    name, uid = source.name, source.session_uid
    image_name = image_base_name(source.data)
    spec = TRIPO_MODELS[model]
    with TemporaryDirectory(prefix="anyimage-tripo-") as folder:
        image = Path(folder) / "selection.png"
        bounds = save_tripo_selection(source, path, target, image)
        yield 0.05, "Uploading selection to Tripo"
        upload = yield from tripo_request("POST", "files", key, files={"file": image})
        yield 0.1, "Generating Tripo model"
        task = yield from tripo_request("POST", "generation/image-to-model", key, json={
            "input": upload["file_token"], "model": spec.version,
            "geometry_quality": "standard", "face_limit": 20000, "orientation": "align_image",
            "smart_low_poly": smart_low_poly, "quad": False,
            "texture": True, "pbr": pbr, "delight": delight,
            "texture_quality": "standard", "texture_version": "v3.5-20260815",
        })
        task_id = task["task_id"]
        print(f"[Any Image] Tripo task {task_id}", flush=True)
        try:
            glb = yield from download_tripo_model(task_id, key, Path(folder) / "model.glb")
            yield 0.95, "Importing Tripo model"
            obj = import_tripo_model(target, glb, bounds, name, image_name, delight=delight)
        except Exception as error:
            raise RuntimeError(f"{error} [Tripo {task_id}]") from error
    activate_conversion_result(target.view_layer, uid, obj)
    push_edit_undo("Generate Tripo Model")
    return obj


def create_tripo_material(imported, name, compensation, folder):
    """Use the glTF importer's texture roles, independent of vendor filenames."""
    if imported is None or imported.node_tree is None:
        raise ValueError("The Tripo model has no material")
    textures = {
        node.label.upper(): node.image for node in imported.node_tree.nodes
        if node.type == "TEX_IMAGE" and node.image
    }
    color = textures.get("BASE COLOR")
    if color is None:
        raise ValueError("The Tripo model has no color texture")
    space, factor = compensation
    if space == "sRGB" or not factor:
        color.name = f"{name}_color.{color.file_format.lower()}"
        color.colorspace_settings.name = "sRGB"
        color.alpha_mode = "STRAIGHT"
    else:
        color = create_crop_color_image(name, ImageFormat.capture(color), image_rgba(color), compensation)
    normal = textures.get("NORMAL MAP")
    if normal:
        normal.name = f"{name}_normal.{normal.file_format.lower()}"
        normal.colorspace_settings.is_data = True
    packed = textures.get("METALLIC ROUGHNESS")
    if packed is None:
        return create_image_material(color, normal_image=normal, material_name=name)

    import OpenImageIO as oiio

    material = bpy.data.materials.new(name)
    shader = create_image_shader(material)
    tree = material.node_tree
    color_node = create_image_texture(tree.nodes, color, 300)
    tree.links.new(color_node.outputs["Color"], shader.inputs["Base Color"])
    tree.links.new(color_node.outputs["Alpha"], shader.inputs["Alpha"])
    pixels = image_rgba(packed)
    for channel, role, y in ((2, "Metallic", 0), (1, "Roughness", -300)):
        path = folder / f"{role.lower()}.png"
        buffer = oiio.ImageBuf(byte_pixels(pixels[..., channel:channel + 1]))
        if not buffer.write(str(path)):
            raise OSError(buffer.geterror())
        image = load_geometry_image(path, f"{name}_{path.name}")
        texture = create_image_texture(tree.nodes, image, y)
        tree.links.new(texture.outputs["Color"], shader.inputs[role])
    if normal:
        texture = create_image_texture(tree.nodes, normal, -600)
        normal_map = tree.nodes.new("ShaderNodeNormalMap")
        normal_map.location = (-300, -600)
        tree.links.new(texture.outputs["Color"], normal_map.inputs["Color"])
        tree.links.new(normal_map.outputs["Normal"], shader.inputs["Normal"])
    tree.nodes.active = color_node
    return material


def import_tripo_model(target, model, bounds, name, image_name, *, delight):
    """Isolate the glTF importer from the user's current scene and selection."""
    from mathutils import Matrix, Vector

    collection = target.require_collection()
    # Only clean up unused data created by this import, in dependency order.
    existing = [(items, set(items)) for items in (bpy.data.meshes, bpy.data.materials, bpy.data.images)]
    scene = bpy.data.scenes.new("Tripo Import")
    try:
        with bpy.context.temp_override(
            scene=scene, view_layer=scene.view_layers[0], collection=scene.collection, mode="OBJECT",
        ):
            bpy.ops.import_scene.gltf(
                filepath=str(model), import_pack_images=True, import_select_created_objects=False,
                import_scene_as_collection=False, import_scene_extras=False,
            )
            scene.view_layers[0].update()
        meshes = [obj for obj in scene.objects if obj.type == "MESH"]
        if len(meshes) != 1:
            raise ValueError("Expected a single Tripo mesh")
        obj = meshes[0]
        if len(obj.material_slots) != 1:
            raise ValueError("Expected a single Tripo material")
        # Tripo faces +X after glTF import. Cutout faces -Y with Z up.
        obj.data.transform(Matrix.Rotation(-pi / 2, 4, "Z") @ obj.matrix_world)
        obj.parent = None
        points = np.empty((len(obj.data.vertices), 3), dtype=np.float32)
        obj.data.vertices.foreach_get("co", points.ravel())
        low, high = points.min(axis=0), points.max(axis=0)
        width, _, height = high - low
        if width <= 0 or height <= 0:
            raise ValueError("Invalid Tripo mesh dimensions")
        x_min, x_max, y_min, y_max = bounds
        scale = min((x_max - x_min) / width, (y_max - y_min) / height)
        obj.data.transform(Matrix.Scale(scale, 4) @ Matrix.Translation(-Vector((low + high) / 2)))
        obj.matrix_world = build_image_plane_matrix(target.matrix_world, bounds)
        obj.name = obj.data.name = name
        if "name" in obj.data:
            del obj.data["name"]
        compensation = ("sRGB", 0.0) if delight else target.compensation
        obj.active_material = create_tripo_material(obj.active_material, image_name, compensation, model.parent)
        collection.objects.link(obj)
    finally:
        for item in list(scene.objects):
            if item.users_collection == (scene.collection,):
                bpy.data.objects.remove(item, do_unlink=True)
        bpy.data.scenes.remove(scene)
        for items, original in existing:
            for item in set(items) - original:
                if item.users == 0:
                    items.remove(item)
    layers = target.scene.view_layers[:]
    layer = target.view_layer if target.view_layer in layers else layers[0]
    layer.update()
    return obj
