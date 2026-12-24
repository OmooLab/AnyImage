"""Prepare model inputs in the job directory."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
import tempfile

import numpy as np

from ..ai_preferences import MAX_MAX_AI_INPUT_SIZE
from .animation import frame_path
from .image import byte_pixels
from .color_space import linear_rgb_to_srgb
from .hdr_image import is_hdr_source, source_encoded_rgba


def limited_image_size(image_size, max_input_size):
    """Fit a model input to the configured longest edge without upscaling."""
    width, height = map(int, image_size)
    if width < 1 or height < 1:
        raise ValueError("Image dimensions must be positive")
    maximum = int(max_input_size)
    if not 1 <= maximum <= MAX_MAX_AI_INPUT_SIZE:
        raise ValueError(f"Maximum AI Input Size must be between 1 and {MAX_MAX_AI_INPUT_SIZE} pixels")
    longest = max(width, height)
    if longest <= maximum:
        return width, height
    scale = maximum / longest
    return max(1, round(width * scale)), max(1, round(height * scale))


def build_hdr_recognition_rgba(rgba, alpha_mode):
    """Compress HDR highlights for model recognition using straight RGB."""
    preview = np.empty(rgba.shape, dtype=np.float32)

    def map_rows(top):
        rows = slice(top, top + 64)
        source = rgba[rows]
        alpha = source[..., 3]
        rgb = np.array(source[..., :3].transpose(2, 0, 1), dtype=np.float64, order="C")
        np.maximum(rgb, 0, out=rgb)
        if alpha_mode in {"PREMUL", "STRAIGHT"}:
            rgb[:, alpha == 0] = 0
        luminance = 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]
        rgb /= 1 + luminance
        encoded = linear_rgb_to_srgb(rgb.astype(np.float32))
        preview[rows, :, :3] = np.clip(encoded, 0, 1).transpose(1, 2, 0)
        preview[rows, :, 3] = np.clip(alpha, 0, 1)

    # Workers only touch independent NumPy rows; all Blender access stays on the caller.
    with ThreadPoolExecutor(max_workers=4) as workers:
        list(workers.map(map_rows, range(0, len(rgba), 64)))
    return preview


def resize_ai_input(rgba, size, panorama=False):
    """Filter recognition colors independently of the visibility mask."""
    import OpenImageIO as oiio

    width, height = size
    roi = oiio.ROI(0, width, 0, height)

    def resize(channels, filter_name):
        # Blender pixel views can have negative row strides.
        source = oiio.ImageBuf(np.ascontiguousarray(channels))
        result = oiio.ImageBufAlgo.resize(source, filtername=filter_name, roi=roi)
        if result.has_error:
            raise RuntimeError(result.geterror())
        return result.get_pixels(oiio.FLOAT)

    output = np.empty((height, width, 4), dtype=np.float32)
    output[..., :3] = resize(rgba[..., :3], "lanczos3")
    if panorama:
        output[..., 3:] = resize(rgba[..., 3:], "box")
    else:
        # Exact pixel centers keep nearest-neighbor ties consistent across rows.
        x = (2 * np.arange(width) + 1) * rgba.shape[1] // (2 * width)
        y = (2 * np.arange(height) + 1) * rgba.shape[0] // (2 * height)
        output[..., 3] = rgba[y[:, None], x, 3]
    return np.clip(output, 0, 1, out=output)


def prepare_ai_input(
    image, rgba, *, path, bounds=None, max_input_size=None, panorama=False, source_rgba=None, as_bytes=False,
):
    """Write the current pixel buffer, mapping HDR only for model recognition."""
    hdr = is_hdr_source(image, rgba)
    if image.is_float:
        rgba = source_encoded_rgba(image, rgba) if source_rgba is None else source_rgba
    if bounds is not None:
        left, top, right, bottom = bounds
        rgba = rgba[top:bottom, left:right]
    size = rgba.shape[1::-1]
    if max_input_size is not None:
        size = limited_image_size(size, max_input_size)
    if panorama:
        height = max(1, size[0] // 2)
        size = (2 * height, height)
    if image.is_float:
        if not np.isfinite(rgba).all():
            raise ValueError("AI input requires finite RGBA values")
        if hdr and not image.colorspace_settings.is_data:
            rgba = build_hdr_recognition_rgba(rgba, image.alpha_mode)
        rgba = np.clip(rgba, 0, 1)
    if size != rgba.shape[1::-1]:
        rgba = resize_ai_input(rgba, size, panorama)
    elif as_bytes or not image.is_float:
        rgba = byte_pixels(rgba)
    return save_ai_input(rgba, path)


def save_ai_input(rgba, path):
    """Write an RGBA snapshot without taking ownership of its directory."""
    np.save(path, np.ascontiguousarray(rgba), allow_pickle=False)
    return Path(path)


@contextmanager
def edit_inputs(parameters, source):
    """Keep snapshots alive through the server call and result writeback."""
    if source and not source["format"].is_float:
        parameters["inputs"] = [str(frame_path(source, i)) for i in range(source["count"])]
        if source["format"].alpha_mode != "STRAIGHT":
            parameters["alpha_mode"] = source["format"].alpha_mode
        yield
        return
    with tempfile.TemporaryDirectory(prefix="anyimage-input-") as folder:
        directory = Path(folder)
        if source:
            parameters["inputs"] = [str(directory / f"{i + 1:06}.npy") for i in range(source["count"])]
        else:
            parameters["inputs"] = [str(directory / "input.npy")]
        yield directory
