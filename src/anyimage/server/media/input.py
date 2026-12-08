"""Size AI inputs, read Blender RGBA snapshots and prepare model tensors."""


DEFAULT_MAX_AI_INPUT_SIZE = 2048
MIN_MAX_AI_INPUT_SIZE = 256
MAX_MAX_AI_INPUT_SIZE = 8192


def normalized_max_input_size(value):
    size = int(value)
    if size < 1 or size > MAX_MAX_AI_INPUT_SIZE:
        raise ValueError(
            f"Maximum AI Input Size must be between 1 and "
            f"{MAX_MAX_AI_INPUT_SIZE} pixels"
        )
    return size


def limited_image_size(image_size, max_input_size=DEFAULT_MAX_AI_INPUT_SIZE):
    width, height = (int(value) for value in image_size)
    if width < 1 or height < 1:
        raise ValueError("Image dimensions must be positive")
    maximum = normalized_max_input_size(max_input_size)
    longest = max(width, height)
    if longest <= maximum:
        return width, height
    scale = maximum / longest
    return max(1, round(width * scale)), max(1, round(height * scale))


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


def imagenet_rgb_tensor(image):
    """Normalize RGB with ImageNet statistics and return a contiguous NCHW tensor."""
    import numpy as np

    array = np.asarray(image, dtype=np.float32) / 255.0
    array -= np.array((0.485, 0.456, 0.406), dtype=np.float32)
    array /= np.array((0.229, 0.224, 0.225), dtype=np.float32)
    return np.ascontiguousarray(array.transpose(2, 0, 1)[None])
