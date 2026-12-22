"""Validate Blender inputs and stream frame sequences and OpenEXR results."""

import struct
from contextlib import contextmanager
from pathlib import Path


def load_rgba_array(path):
    """Read a validated RGBA snapshot without changing its precision."""
    import numpy as np

    try:
        rgba = np.load(path, allow_pickle=False)
    except (OSError, ValueError, EOFError) as error:
        raise ValueError("Unable to read the AI image input") from error
    if not isinstance(rgba, np.ndarray):
        rgba.close()
        raise ValueError("Expected a single RGBA array")
    if rgba.ndim != 3 or rgba.shape[2] != 4 or not rgba.size:
        raise ValueError("AI input must be a nonempty RGBA image")
    if rgba.dtype == np.uint8:
        return rgba
    if rgba.dtype != np.float32 or not (rgba.min() >= 0 and rgba.max() <= 1):
        raise ValueError("AI input must contain uint8 or normalized float32 values")
    return rgba


def load_ai_input(path):
    """Read normalized float RGBA for geometry models."""
    import numpy as np

    rgba = load_rgba_array(path)
    if rgba.dtype == np.uint8:
        return rgba.astype(np.float32) * np.float32(1 / 255)
    return rgba


def restore_alpha_mask(alpha, size):
    """Validate foreground probabilities and resize them without quantizing alpha."""
    import numpy as np
    from PIL import Image

    # A sigmoid can overshoot the unit interval by a float32 rounding error.
    if not np.isfinite(alpha).all() or alpha.min() < -1e-6 or alpha.max() > 1 + 1e-6:
        raise RuntimeError("Invalid foreground probability mask")
    mask = Image.fromarray(alpha).resize(size, Image.Resampling.BILINEAR)
    return np.clip(np.asarray(mask, dtype=np.float32), 0.0, 1.0)


def read_frame(path, *, alpha):
    import numpy as np
    from PIL import Image

    if path.suffix == ".npy":
        return load_rgba_array(path)
    with Image.open(path) as source:
        if source.format not in {"JPEG", "PNG", "WEBP"} or source.mode not in {"RGB", "RGBA", "L", "LA", "P"}:
            raise ValueError(f"Unsupported sequence frame: {path}")
        if source.format == "PNG":
            with path.open("rb") as file:
                if file.read(25)[24] > 8:
                    raise ValueError(f"Expected an 8-bit PNG: {path}")
        frame = source.convert("RGBA")
    if alpha == "NONE":
        frame.putalpha(255)
    elif alpha == "PREMUL" and frame.getextrema()[3][0] < 255:
        raise ValueError(f"Expected straight alpha: {path}")
    return np.asarray(frame)


def job_frames(context, parameters, *, progress_start):
    """Read RGBA frames in the order supplied by Blender."""
    inputs = parameters["inputs"]
    count = len(inputs)
    if not count:
        raise ValueError("Expected at least one input frame")
    for index, path in enumerate(inputs, 1):
        context.check_cancelled()
        rgba = read_frame(Path(path), alpha=parameters.get("alpha_mode", "STRAIGHT"))
        if index == 1:
            shape, dtype = rgba.shape, rgba.dtype
        elif rgba.dtype != dtype:
            raise ValueError(f"Unexpected frame precision: {path}")
        elif rgba.shape != shape:
            raise ValueError(f"Unexpected frame size: {path}")
        yield rgba
        if index < count:
            context.progress(progress_start + (1 - progress_start) * index / count,
                             "Frame {index}/{count}", index=index, count=count)


def write_frame(output, pixels, count):
    """Use the first prediction to describe the whole NPY array."""
    import numpy as np

    if output.tell() == 0:
        np.lib.format.write_array_header_1_0(output, {
            "descr": pixels.dtype.str, "fortran_order": False, "shape": (count, *pixels.shape),
        })
    pixels.tofile(output)


@contextmanager
def npy_output(context, name):
    path = context.directory / f"{name}.npy"
    try:
        with path.open("wb") as output:
            yield output
            context.check_cancelled()
    except Exception:
        path.unlink(missing_ok=True)
        raise


def _exr_attribute(name, kind, value):
    return f"{name}\0{kind}\0".encode("ascii") + struct.pack("<I", len(value)) + value


def _exr_channels():
    return b"".join(
        name.encode("ascii")
        + b"\0"
        + struct.pack("<iB3xii", 2, 0, 1, 1)
        for name in ("A", "B", "G", "R")
    ) + b"\0"


def write_float_exr(rgba, output_path):
    """Write one uncompressed scanline RGBA OpenEXR without extra dependencies."""
    import numpy as np

    rgba = np.asarray(rgba, dtype=np.float32)
    if rgba.ndim != 3 or rgba.shape[2] != 4:
        raise ValueError("EXR image must contain RGBA float pixels")
    height, width = rgba.shape[:2]
    if width <= 0 or height <= 0:
        raise ValueError("EXR image dimensions must be positive")
    box = struct.pack("<iiii", 0, 0, width - 1, height - 1)
    header = b"".join(
        (
            struct.pack("<II", 20000630, 2),
            _exr_attribute("channels", "chlist", _exr_channels()),
            _exr_attribute("compression", "compression", b"\0"),
            _exr_attribute("dataWindow", "box2i", box),
            _exr_attribute("displayWindow", "box2i", box),
            _exr_attribute("lineOrder", "lineOrder", b"\0"),
            _exr_attribute("pixelAspectRatio", "float", struct.pack("<f", 1.0)),
            _exr_attribute("screenWindowCenter", "v2f", struct.pack("<ff", 0.0, 0.0)),
            _exr_attribute("screenWindowWidth", "float", struct.pack("<f", 1.0)),
            b"\0",
        )
    )
    row_size = width * 4 * 4
    block_size = 8 + row_size
    first_block = len(header) + height * 8
    output_path = Path(output_path)
    with output_path.open("wb") as output:
        output.write(header)
        offsets = first_block + np.arange(height, dtype=np.uint64) * block_size
        output.write(offsets.astype("<u8", copy=False))
        for row in range(height):
            output.write(struct.pack("<iI", row, row_size))
            # Each scanline stores complete A, B, G and R channels in order.
            output.write(np.ascontiguousarray(rgba[row, :, ::-1].T, dtype="<f4"))
    return output_path
