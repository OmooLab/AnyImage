"""Prepare, interpret and normalize material color images."""

import tempfile
from contextlib import contextmanager
from pathlib import Path

import bpy

from .image import (
    ImageFormat,
    image_base_name,
    image_rgba,
    is_animated_image,
)


VIEW_TRANSFORM_COLOR_SPACES = (
    ("ACES 1.3", "ACES 1.3 sRGB"),
    ("ACES 2.0", "ACES 2.0 sRGB"),
    ("AgX", "AgX Base sRGB"),
    ("Filmic", "Filmic sRGB"),
    ("Khronos PBR Neutral", "Khronos PBR Neutral sRGB"),
)


def material_color_space_name(scene):
    view_settings = getattr(scene, "view_settings", None)
    view_transform = getattr(view_settings, "view_transform", "")
    normalized = str(view_transform).strip().casefold()
    for view_name, color_space in VIEW_TRANSFORM_COLOR_SPACES:
        if normalized.startswith(view_name.casefold()):
            return color_space
    return "sRGB"


def compensated_rgba(rgba, scene):
    """Return straight scene-linear colors, or None for plain sRGB."""
    from ..preferences import addon_preferences
    from .color_space import srgb_to_linear_rgb

    factor = getattr(addon_preferences(), "color_compensation", 0.3)
    space = material_color_space_name(scene)
    if not factor or space == "sRGB":
        return None
    linear = _decode_rgba(rgba, space, False, allow_missing=True)
    if linear is None:
        return None
    source_rgb = srgb_to_linear_rgb(rgba[..., :3])
    if space == "ACES 2.0 sRGB":
        _restore_aces_shadow_color(linear[..., :3], source_rgb, rgba[..., :3])
        _restore_aces_highlight_color(linear[..., :3], source_rgb, rgba[..., :3])
    linear[..., :3] *= factor
    linear[..., :3] += (1 - factor) * source_rgb
    return linear


def _restore_aces_shadow_color(inverse, source, encoded):
    """Keep near-black channel differences small at the inverse luminance."""
    import numpy as np

    peak = encoded.max(axis=-1)
    mask = peak < 16 / 255
    if not mask.any():
        return
    # Use absolute code differences because ratios are unstable near zero.
    spread = np.ptp(encoded[mask], axis=-1) * 255
    weight = (1 - peak[mask] * 255 / 16) * np.clip((4 - spread) / 3, 0, 1)
    weight = weight * weight * (3 - 2 * weight)
    delta = source[mask] - inverse[mask]
    delta -= (delta @ np.array([.2126, .7152, .0722], np.float32))[:, None]
    inverse[mask] += weight[:, None] * delta


def _restore_aces_highlight_color(inverse, source, encoded):
    """Blend near-white highlights toward source chromaticity at the inverse luminance."""
    import numpy as np

    # Require all three sRGB channels to approach white so saturated lights keep their color.
    minimum = encoded.min(axis=-1)
    mask = minimum > 220 / 255
    if not mask.any():
        return
    weight = np.clip((minimum[mask] * 255 - 220) / 30, 0, 1)
    weight = weight * weight * (3 - 2 * weight)
    luma = np.array([.2126, .7152, .0722], dtype=np.float32)
    original = source[mask]
    highlight = inverse[mask]
    gain = (highlight @ luma) / (original @ luma)
    inverse[mask] = highlight + weight[:, None] * (original * gain[:, None] - highlight)


def decode_color_image(image, color_space, rgba=None):
    """Evaluate RGB through Blender color management, preserving alpha."""
    if rgba is None:
        rgba = image_rgba(image)
    return _decode_rgba(rgba, color_space, image.is_float)


def _decode_rgba(rgba, color_space, is_float, *, allow_missing=False):
    import numpy as np

    if not np.isfinite(rgba).all():
        raise ValueError("Color decoding requires finite RGBA values")
    height, width = rgba.shape[:2]
    reader = bpy.data.images.new("Color Decode", width=width, height=height, alpha=True, float_buffer=is_float)
    scene = decoded = None
    try:
        try:
            reader.colorspace_settings.name = color_space
        except (TypeError, ValueError):
            if allow_missing:
                return None
            raise
        reader.alpha_mode = "STRAIGHT"
        opaque = rgba.copy()
        opaque[..., 3] = 1
        reader.pixels.foreach_set(np.flipud(opaque).ravel())
        scene = bpy.data.scenes.new("Color Decode")
        settings = scene.render.image_settings
        settings.file_format = "OPEN_EXR"
        settings.color_mode = "RGB"
        settings.color_depth = "32"
        with tempfile.TemporaryDirectory(prefix="anyimage-color-") as directory:
            path = Path(directory) / "linear.exr"
            reader.save_render(str(path), scene=scene)
            decoded = bpy.data.images.load(str(path), check_existing=False)
            linear = image_rgba(decoded)
            linear[..., 3] = rgba[..., 3]
        return linear
    finally:
        if decoded is not None:
            bpy.data.images.remove(decoded)
        if scene is not None:
            bpy.data.scenes.remove(scene)
        bpy.data.images.remove(reader)


def linear_color_rgba(image, rgba=None, *, material_space=None):
    """Read straight-alpha linear RGB while preserving the image alpha."""
    import numpy as np
    from .color_space import srgb_to_linear_rgb

    space = material_space or image.colorspace_settings.name
    mode = image.alpha_mode
    rgba = image_rgba(image) if rgba is None else rgba.copy()
    if material_space is not None and image.is_float and mode == "NONE":
        rgba[..., 3] = 1
    if not image.is_float and space == "sRGB":
        rgba[..., :3] = srgb_to_linear_rgb(rgba[..., :3])
    elif not (image.is_float and (space == "Linear Rec.709" or (material_space is None and image.colorspace_settings.is_data))):
        rgba = decode_color_image(image, space, rgba)
    if image.is_float and mode in {"STRAIGHT", "PREMUL"}:
        rgba[..., :3] /= np.where(rgba[..., 3:4] > 0, rgba[..., 3:4], 1)
    return rgba


def _luminance_split(values, percentile, *, logarithmic=False):
    """Separate dark and bright luminance by maximum between-class variance."""
    import numpy as np

    values = np.minimum(values, np.quantile(values, percentile))
    if logarithmic:
        values = np.log2(np.maximum(values, 1e-6))
    histogram, edges = np.histogram(values, bins=256)
    centers = (edges[:-1] + edges[1:]) / 2
    counts = np.cumsum(histogram)
    sums = np.cumsum(histogram * centers)
    variance = (sums[-1] * counts - sums * counts[-1]) ** 2 / np.maximum(
        counts * (counts[-1] - counts), 1,
    )
    split = edges[np.argmax(variance[:-1]) + 1]
    return max(float(2 ** split if logarithmic else split), 0.0001)


def estimate_highlight_threshold(image, *, panorama=False, rgba=None, material_space=None):
    """Estimate highlight onset from full RGB and spatial brightness contrast."""
    rgba = linear_color_rgba(image, rgba, material_space=material_space)
    return _highlight_threshold(rgba, panorama)


def _highlight_threshold(rgba, panorama):
    import numpy as np

    if not (rgba[..., 3] > 0.1).any() or not np.isfinite(rgba).all():
        return 1.0
    # Transparent pixels retain the original surroundings; alpha is not a weight.
    luminance = rgba[..., :3] @ np.array((.2126, .7152, .0722))
    if np.ptp(luminance) == 0:
        return 1.0
    high = _luminance_split(luminance, .99)
    bright_fraction = np.mean(luminance > high)
    height, width = luminance.shape
    if panorama:
        band = max(1, height // 3)
        reference = max(float(np.median(luminance[-band:])), .0001)
        subject = float(np.median(luminance[:band]))
        base = high
        target = _luminance_split(luminance, .95, logarithmic=True)
    else:
        rows, columns = max(1, height // 10), max(1, width // 10)
        corners = [np.median(region) for region in (
            luminance[:rows, :columns], luminance[:rows, -columns:],
            luminance[-rows:, :columns], luminance[-rows:, -columns:],
        )]
        dark, typical = np.quantile(corners, (.25, .5))
        reference = max(float(dark), .0001)
        subject = float(np.median(luminance[
            height // 4:height - height // 4, width // 4:width - width // 4,
        ]))
        base = max(high, float(typical))
        target = reference
    # Broaden emission with 5–10% bright area and 2–4x spatial contrast.
    area_weight = np.clip(20 * bright_fraction - 1, 0, 1)
    contrast_weight = np.clip(np.log2(max(subject / reference, .0001)) - 1, 0, 1)
    weight = area_weight * contrast_weight
    return float(np.exp((1 - weight) * np.log(base) + weight * np.log(target)))


def require_static_color_image(image):
    """Reject animated inputs before preparing material resources."""
    if is_animated_image(image):
        raise ValueError("Material conversion supports static images only")


def save_color_png(rgba, path):
    """Write source byte samples without applying Blender color management."""
    from PIL import Image
    from .image import byte_pixels

    Image.fromarray(byte_pixels(rgba)).save(path)


def save_float_png(rgba, path):
    """Preserve SDR float storage using raw 16-bit PNG samples."""
    import numpy as np

    height, width = rgba.shape[:2]
    image = bpy.data.images.new("16-bit color", width, height, alpha=True, float_buffer=True)
    scene = None
    try:
        image.colorspace_settings.name = "Non-Color"
        # Blender's PNG writer divides RGB by nonzero alpha in a float buffer.
        associated = rgba.copy()
        alpha = rgba[..., 3:4]
        associated[..., :3] *= np.where(alpha > 0, alpha, 1)
        image.pixels.foreach_set(associated[::-1].ravel())
        scene = bpy.data.scenes.new("16-bit PNG")
        scene.view_settings.view_transform = "Raw"
        scene.render.dither_intensity = 0
        settings = scene.render.image_settings
        settings.file_format = "PNG"
        settings.color_mode = "RGBA"
        settings.color_depth = "16"
        image.save_render(str(path), scene=scene)
    finally:
        if scene is not None:
            bpy.data.scenes.remove(scene)
        bpy.data.images.remove(image)


def create_material_color_image(source, bounds=None, rgba=None):
    """Pack the selected source pixels as a material PNG or scene-linear EXR."""
    require_static_color_image(source)
    width, height = map(int, source.size)
    if rgba is None:
        rgba = image_rgba(source)
    if rgba.shape != (height, width, 4):
        raise ValueError("The source RGBA does not match the Blender Image")
    left, top, right, bottom = (0, 0, width, height) if bounds is None else map(int, bounds)
    if not (0 <= left < right <= width and 0 <= top < bottom <= height):
        raise ValueError("The material color bounds are outside the image")
    cropped = rgba[top:bottom, left:right]
    return create_crop_color_image(image_base_name(source), ImageFormat.capture(source), cropped)


def material_highlight_threshold(source, rgba, scene, *, panorama=False):
    """Evaluate the full source using the material crop's color interpretation."""
    if not source.is_float:
        linear = compensated_rgba(rgba, scene)
        if linear is not None:
            return _highlight_threshold(linear, panorama)
    space = "Linear Rec.709" if source.is_float else "sRGB"
    return estimate_highlight_threshold(source, rgba=rgba, material_space=space, panorama=panorama)


def write_material_color(directory, fmt, rgba):
    from .hdr_image import save_hdr_image

    path = directory / "color.exr"
    if fmt.is_float:
        save_hdr_image(rgba, path)
        return path
    linear = compensated_rgba(rgba, bpy.context.scene)
    if linear is None:
        path = directory / "color.png"
        save_color_png(rgba, path)
    else:
        save_hdr_image(linear, path, depth="16")
    return path


def load_material_color(path, name, fmt):
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        image.name = f"{name}_color{path.suffix}"
        image.colorspace_settings.name = "Linear Rec.709" if image.is_float else "sRGB"
        if fmt.is_float:
            image.alpha_mode = "PREMUL" if fmt.alpha_mode == "STRAIGHT" else fmt.alpha_mode
        else:
            image.alpha_mode = "STRAIGHT"
        image.pack()
        return image
    except Exception:
        bpy.data.images.remove(image)
        raise


def create_crop_color_image(name, fmt, cropped):
    """Pack a captured material crop without accessing its source datablock."""
    with tempfile.TemporaryDirectory(prefix="anyimage-color-") as directory:
        path = write_material_color(Path(directory), fmt, cropped)
        return load_material_color(path, name, fmt)


@contextmanager
def material_color_image(source, *, bounds=None, rgba=None):
    """Keep the packed image when the result uses it."""
    image = create_material_color_image(source, bounds, rgba)
    try:
        yield image
    except Exception:
        bpy.data.images.remove(image, do_unlink=True)
        raise
    else:
        if image.users == 0:
            bpy.data.images.remove(image)
