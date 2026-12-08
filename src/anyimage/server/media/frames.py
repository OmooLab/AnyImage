"""Stream image job inputs and results in presentation order."""

from contextlib import contextmanager
from pathlib import Path

from .input import load_rgba_array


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
            context.progress(progress_start + (1 - progress_start) * index / count, f"Frame {index}/{count}")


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
