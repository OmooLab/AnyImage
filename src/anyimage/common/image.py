"""Shared Blender Image and Image Empty lifecycle helpers."""

from dataclasses import dataclass
import hashlib
from pathlib import Path

import bpy

image_content_handlers = []

TEMPORARY_IMAGE_PREVIEW_PROPERTY = "anyimage_temporary_preview"
CLIPBOARD_HASH_PROPERTY = "anyimage_clipboard_sha256"

MOVIE_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v", ".mts", ".mpg", ".mpeg"}
IMAGE_NAME_SUFFIXES = (
    *MOVIE_EXTENSIONS,
    ".jpeg",
    ".jpg",
    ".png",
    ".webp",
    ".tiff",
    ".tif",
    ".exr",
    ".hdr",
    ".bmp",
    ".tga",
)


def is_image_empty(candidate):
    return bool(
        candidate
        and getattr(candidate, "type", None) == "EMPTY"
        and getattr(candidate, "empty_display_type", None) == "IMAGE"
        and getattr(candidate, "data", None) is not None
    )


def require_image_empty(object_name):
    """Return a named Image Empty or raise when it is no longer available."""
    source_object = bpy.data.objects.get(object_name)
    if not is_image_empty(source_object):
        raise RuntimeError("The source Image Empty is no longer available")
    return source_object


def media_path(image):
    if not getattr(image, "filepath", ""):
        raise ValueError("Animated image requires a readable external file")
    path = Path(bpy.path.abspath(image.filepath, library=image.library))
    if not path.is_file():
        raise ValueError("Animated image requires a readable external file")
    return path.resolve()


def image_size(image):
    if getattr(image, "source", None) != "SEQUENCE":
        return tuple(getattr(image, "size", (0, 0)))
    path = media_path(image)
    if path.suffix.lower() == ".exr":
        if all(image.size):
            return tuple(image.size)
        try:
            reader = bpy.data.images.load(str(path), check_existing=False)
        except RuntimeError as error:
            raise ValueError("Cannot read the sequence frame") from error
        try:
            return tuple(reader.size)
        finally:
            bpy.data.images.remove(reader)
    from PIL import Image

    try:
        with Image.open(path) as frame:
            return frame.size
    except OSError as error:
        raise ValueError("Cannot read the sequence frame") from error


def image_pixels(image):
    """Read straight-alpha business pixels without changing presentation mode."""
    import numpy as np

    reader = image
    if (
        getattr(image, "alpha_mode", None) == "PREMUL"
        and not getattr(image, "is_dirty", False)
        and not getattr(image, "is_float", False)
        and image.source != "GENERATED"
        and image.packed_file
    ):
        # The packed bytes retain hidden RGB even when Blender displays them premultiplied.
        reader = image.copy()
    try:
        if reader is not image:
            reader.alpha_mode = "STRAIGHT"
        pixels = np.empty(len(reader.pixels), dtype=np.float32)
        reader.pixels.foreach_get(pixels)
    finally:
        if reader is not image:
            bpy.data.images.remove(reader)
    return pixels


def image_rgba(image):
    """Read a top-down RGBA view of Blender's pixel buffer."""
    width, height = image.size
    if width <= 0 or height <= 0:
        raise ValueError("The source image has no readable dimensions")
    return image_pixels(image).reshape(height, width, 4)[::-1]


def is_animated_image(image):
    return getattr(image, "source", None) in {"MOVIE", "SEQUENCE"}


def image_user_settings(source_object):
    """Return an image owner's playback settings as a four-item tuple."""
    image_user = source_object.image_user
    return (
        image_user.frame_start,
        image_user.frame_offset,
        image_user.frame_duration,
        image_user.use_cyclic,
    )


def playback_frame(timing, scene_frame=None):
    """Map the scene frame to the one-based media frame."""
    start, offset, duration, cyclic = timing
    if scene_frame is None:
        scene_frame = bpy.context.scene.frame_current
    position = scene_frame - start
    if duration > 0:
        position = position % duration if cyclic else min(max(position, 0), duration - 1)
    return offset + position + 1


def set_playback(owner, timing, refresh=True):
    user = owner.image_user
    user.frame_start, user.frame_offset, user.frame_duration, user.use_cyclic = timing
    user.use_auto_refresh = refresh
    if user.frame_duration > 0:
        user.frame_current = playback_frame(timing)


def image_base_name(image):
    name = image.name
    lower_name = name.lower()
    for suffix in IMAGE_NAME_SUFFIXES:
        suffix_index = lower_name.rfind(suffix)
        if suffix_index <= 0:
            continue
        trailing = name[suffix_index + len(suffix) :]
        if trailing and not (
            trailing.startswith(".") and trailing[1:].isdigit()
        ):
            continue
        return f"{name[:suffix_index]}{trailing}"
    return name


def is_static_image(image):
    """Return whether an Image has valid dimensions and a static source."""
    try:
        width, height = (int(value) for value in image.size)
        return width > 0 and height > 0 and not is_animated_image(image)
    except (AttributeError, ReferenceError, TypeError, ValueError):
        return False


def create_linear_image_edit_result(source_image, linear_rgba):
    """Create an edited image from top-down scene-linear RGBA."""
    from .color_space import linear_rgba_to_image

    rgba = linear_rgba_to_image(source_image, linear_rgba)
    return create_image_edit_result(source_image, rgba)


@dataclass(frozen=True)
class ImageFormat:
    """Local color and storage settings captured with job pixels."""

    color_space: str
    alpha_mode: str
    is_float: bool

    @classmethod
    def capture(cls, image):
        return cls(image.colorspace_settings.name, image.alpha_mode, image.is_float)


def byte_pixels(rgba):
    """Quantize normalized RGBA to byte pixels in strips."""
    import numpy as np

    pixels = np.empty(rgba.shape, dtype=np.uint8)
    # Quantize in strips to avoid a second full-size float buffer.
    for top in range(0, len(rgba), 128):
        rows = slice(top, top + 128)
        values = np.clip(rgba[rows], 0, 1)
        values *= 255
        values += 0.5
        pixels[rows] = values
    return pixels


def set_edit_settings(image, source):
    image.name = source.name
    image.colorspace_settings.name = source.colorspace_settings.name
    image.alpha_mode = source.alpha_mode
    image.use_view_as_render = source.use_view_as_render


def load_image_edit_result(path, source):
    """Interpret the encoded result using the source image settings."""
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        set_edit_settings(image, source)
        return image
    except Exception:
        bpy.data.images.remove(image)
        raise


def create_image_edit_result(source_image, rgba):
    """Write top-down RGBA to a new Blender image in the source format."""
    if rgba.ndim != 3 or rgba.shape[2] != 4 or not rgba.size:
        raise ValueError("Expected a nonempty RGBA image")
    height, width = rgba.shape[:2]
    image = bpy.data.images.new(
        source_image.name,
        width=width, height=height, alpha=True, float_buffer=source_image.is_float,
    )
    try:
        set_edit_settings(image, source_image)
        image.pixels.foreach_set(rgba[::-1].ravel())
        image.update()
    except Exception:
        bpy.data.images.remove(image, do_unlink=True)
        raise
    return image


def owner_image(owner):
    """Return the Image assigned to an Empty, texture or image node input."""
    if is_image_empty(owner):
        return owner.data
    if hasattr(owner, "image"):
        return owner.image
    inputs = getattr(owner, "inputs", None)
    socket = inputs.get("Image") if inputs is not None else None
    return getattr(socket, "default_value", None)


def assign_owner_image(owner, image):
    """Bind an image to an Empty, texture or Geometry Nodes image input."""
    if getattr(owner, "type", None) == "EMPTY":
        owner.data = image
    elif hasattr(owner, "image"):
        owner.image = image
    else:
        socket = getattr(owner, "inputs", {}).get("Image")
        if not hasattr(socket, "default_value"):
            raise RuntimeError("The image node has no assignable image input")
        socket.default_value = image


def has_other_image_user(owner, *, removed_objects=()):
    """Check actual Image references, excluding editor display and Fake User."""
    tree = owner.id_data if hasattr(owner, "inputs") else None
    image = owner_image(owner)
    for user in bpy.data.user_map(subset={image})[image]:
        if isinstance(user, bpy.types.Screen):
            continue
        if user == owner or user in removed_objects:
            continue
        if tree is not None and (user == tree or getattr(user, "node_tree", None) == tree):
            if any(
                other != owner and owner_image(other) == image
                for other in tree.nodes
            ):
                return True
        else:
            return True
    return False


def pixel_digest(pixels):
    """Identify complete pixels without retaining a full-size snapshot."""
    import numpy as np

    pixels = np.asarray(pixels)
    digest = hashlib.sha256()
    if pixels.flags.c_contiguous:
        digest.update(memoryview(pixels))
    else:
        for row in pixels:
            digest.update(memoryview(np.ascontiguousarray(row)))
    return digest.digest()


def image_content_signature(image, rgba=None):
    """Identify the current pixels and their interpretation across pending edits."""
    return (
        tuple(image.size), image.source, image.is_float,
        image.colorspace_settings.name, image.alpha_mode,
        pixel_digest(image_rgba(image) if rgba is None else rgba),
    )


def image_content_state(image):
    """Capture encoded content and pixels that must survive image reloading."""
    state = {
        "source": image.source,
        "filepath": image.filepath_raw,
        "colorspace": image.colorspace_settings.name,
        "alpha_mode": image.alpha_mode,
        "packed": None,
        "pixels": None,
    }
    if is_animated_image(image):
        return state
    # Reloading float images can change color and alpha representation.
    pixels = image_pixels(image) if image.is_dirty or image.is_float else None
    return {
        **state,
        "file_format": image.file_format,
        "packed": bytes(image.packed_file.data) if image.packed_file else None,
        "pixels": pixels,
        "size": tuple(image.size),
        "generated": {
            name: getattr(image, name)
            for name in ("generated_width", "generated_height", "generated_type",
                         "use_generated_float")
        },
        "generated_color": tuple(image.generated_color),
    }


def restore_image_content(image, state):
    """Apply captured image content while retaining the destination ID."""
    if image.packed_file:
        image.source = "FILE"
        image.unpack(method="REMOVE")
    image.filepath_raw = state["filepath"]
    image.source = state["source"]
    if state["source"] == "GENERATED":
        for name, value in state["generated"].items():
            setattr(image, name, value)
        image.generated_color = state["generated_color"]
    image.colorspace_settings.name = state["colorspace"]
    image.alpha_mode = state["alpha_mode"]
    if "file_format" in state:
        image.file_format = state["file_format"]
    if state["packed"] is not None:
        data = state["packed"]
        image.source = "FILE"
        image.pack(data=data, data_len=len(data))
        image.source = state["source"]
        # Discard cached pixels so Blender reads the packed edit instead of reloading the source file.
        image.buffers_free()
    else:
        image.reload()
    if state["pixels"] is not None:
        if tuple(image.size) != state["size"]:
            image.scale(*state["size"])
        image.pixels.foreach_set(state["pixels"])
        image.update()
    refresh_image_content(image)


def pack_image_result(result, destination=None, *, filepath=None):
    """Pack the finished image with its own channels before transferring it."""
    if not result.packed_file or result.is_dirty:
        result.pack()
    if destination is None or destination == result:
        return
    state = image_content_state(result)
    if filepath is not None:
        state["filepath"] = filepath
    restore_image_content(destination, state)


def refresh_image_content(image):
    """Invalidate previews and notify consumers after image content changes."""
    preview = image.preview
    if preview is not None:
        preview.reload()
    for handler in tuple(image_content_handlers):
        handler(image)


def replace_image(owner, result_image, *, timing=None, placement_bounds=None, removed_objects=()):
    """Commit an edit to an Empty or texture, preserving other users and undoing partial writes."""
    source = owner_image(owner)
    fake_user = source.use_fake_user
    playback = image_user_settings(owner)
    refresh = owner.image_user.use_auto_refresh
    original = None
    alignment = None
    try:
        if placement_bounds is not None:
            alignment = empty_display_alignment(owner, image_size(source), tuple(result_image.size), placement_bounds)
            previous = owner.empty_display_size, tuple(owner.empty_image_offset)
        source.use_fake_user = True
        if not is_animated_image(result_image):
            pack_image_result(result_image)
        final = result_image
        if not has_other_image_user(owner, removed_objects=removed_objects):
            original = image_content_state(source)
            restore_image_content(source, image_content_state(result_image))
            final = source
        assign_owner_image(owner, final)
        if timing is not None:
            set_playback(owner, timing)
        if alignment is not None:
            owner.empty_display_size, owner.empty_image_offset = alignment
        return final
    except Exception:
        if original is not None:
            restore_image_content(source, original)
        assign_owner_image(owner, source)
        if alignment is not None:
            owner.empty_display_size, owner.empty_image_offset = previous
        set_playback(owner, playback, refresh)
        raise
    finally:
        source.use_fake_user = fake_user
        if result_image.users == 0:
            bpy.data.images.remove(result_image)


def display_dimensions(display_size, size):
    width, height = size
    if width <= 0 or height <= 0:
        raise ValueError("The source image has no readable dimensions")
    aspect = width / height
    if aspect >= 1:
        return display_size, display_size / aspect
    return display_size * aspect, display_size


def image_empty_bounds(source_object, size=None):
    if size is None:
        size = image_size(source_object.data)
    width, height = display_dimensions(float(source_object.empty_display_size), size)
    offset = source_object.empty_image_offset
    x_min = float(offset[0]) * width
    y_min = float(offset[1]) * height
    return x_min, x_min + width, y_min, y_min + height


def crop_plane_bounds(bounds, crop_bounds, source_size):
    source_width, source_height = (float(value) for value in source_size)
    left, top, right, bottom = (float(value) for value in crop_bounds)
    x_min, x_max, y_min, y_max = bounds
    width = x_max - x_min
    height = y_max - y_min
    return (
        x_min + left * width / source_width,
        x_min + right * width / source_width,
        y_max - bottom * height / source_height,
        y_max - top * height / source_height,
    )


def empty_display_alignment(source_object, source_size, output_size, placement_bounds):
    """Center an edited Image Empty on the selected part of its source."""
    left, top, right, bottom = placement_bounds
    if min(*source_size, *output_size) <= 0 or right <= left or bottom <= top:
        raise ValueError("The edited image placement is invalid")
    bounds = image_empty_bounds(source_object, source_size)
    x_min, x_max, y_min, y_max = crop_plane_bounds(bounds, placement_bounds, source_size)
    display_size = max(x_max - x_min, y_max - y_min)
    width, height = display_dimensions(display_size, output_size)
    return display_size, (
        (x_min + x_max) * 0.5 / width - 0.5,
        (y_min + y_max) * 0.5 / height - 0.5,
    )
