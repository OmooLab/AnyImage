"""Projective image transforms and alpha-aware pixel sampling."""

import math

import numpy as np


MAX_PROJECTIVE_OUTPUT_DIMENSION = 8192
MAX_PROJECTIVE_OUTPUT_PIXELS = 16_777_216
PROJECTIVE_CHUNK_ROWS = 64


def homography_from_points(source, target):
    """Return a projective transform mapping four source points to target."""
    source = np.asarray(source, dtype=np.float64)
    target = np.asarray(target, dtype=np.float64)
    if source.shape != (4, 2) or target.shape != (4, 2):
        raise ValueError("A homography requires four source and target points")
    rows = []
    for (x, y), (u, v) in zip(source, target):
        rows.extend(
            (
                (x, y, 1.0, 0.0, 0.0, 0.0, -u * x, -u * y),
                (0.0, 0.0, 0.0, x, y, 1.0, -v * x, -v * y),
            )
        )
    matrix = np.asarray(rows, dtype=np.float64)
    if np.linalg.cond(matrix) > 1e12:
        raise ValueError("The projective transform is too degenerate")
    coefficients = np.linalg.solve(matrix, target.ravel())
    return np.append(coefficients, 1.0).reshape((3, 3))


def homogeneous_points(points):
    """Append W=1 to image coordinates without changing their grid shape."""
    points = np.asarray(points, dtype=np.float64)
    if points.shape[-1:] != (2,):
        raise ValueError("Projective points must contain X and Y")
    result = np.ones((*points.shape[:-1], 3), dtype=np.float64)
    result[..., :2] = points
    return result


def transform_homography(points, matrix):
    """Transform a complete Rectify grid, rejecting any invalid projection."""
    if np.ndim(points) < 2:
        raise ValueError("Projective points must contain X and Y")
    mapped = homogeneous_points(points) @ np.asarray(matrix, dtype=np.float64).T
    if np.any(np.abs(mapped[..., 2]) <= 1e-12):
        raise ValueError("The projective transform reaches infinity")
    result = mapped[..., :2] / mapped[..., 2:]
    if not np.isfinite(result).all():
        raise ValueError("The projective transform is not finite")
    return result


def quad_edge_dimensions(quad):
    """Estimate a quad's width and height from the lengths of opposing edges."""
    quad = np.asarray(quad, dtype=np.float64)
    if quad.shape != (4, 2) or not np.isfinite(quad).all():
        raise ValueError("Projective output requires four valid corners")
    width_pixels = 0.5 * (
        np.linalg.norm(quad[1] - quad[0]) + np.linalg.norm(quad[2] - quad[3])
    )
    height_pixels = 0.5 * (
        np.linalg.norm(quad[2] - quad[1]) + np.linalg.norm(quad[3] - quad[0])
    )
    return width_pixels, height_pixels


def projective_output_size(
    quad,
    aspect_ratio,
    max_dimension=MAX_PROJECTIVE_OUTPUT_DIMENSION,
    max_pixels=MAX_PROJECTIVE_OUTPUT_PIXELS,
):
    """Choose a detail-preserving output size for a source-space quad."""
    width_pixels, height_pixels = quad_edge_dimensions(quad)
    if not math.isfinite(aspect_ratio) or aspect_ratio <= 0.0:
        raise ValueError("Projective output aspect ratio must be greater than zero")
    if min(width_pixels, height_pixels) <= 1e-8:
        raise ValueError("Projective output corners are too close together")
    height = (aspect_ratio * width_pixels + height_pixels) / (
        aspect_ratio * aspect_ratio + 1.0
    )
    width = aspect_ratio * height
    return limited_output_size(width, height, max_dimension, max_dimension, max_pixels)


def limited_output_size(width, height, max_width, max_height, max_pixels=MAX_PROJECTIVE_OUTPUT_PIXELS):
    """Fit the output within both axis limits and the total pixel budget."""
    pixel_scale = math.sqrt(float(max_pixels) / max(width * height, 1.0))
    scale = min(1.0, max_width / width, max_height / height, pixel_scale)
    return max(2, round(width * scale)), max(2, round(height * scale))


def pixel_center_blocks(width, height, origin=(0, 0), step=(1, 1)):
    """Yield row slices and their sampling grids in image or screen coordinates."""
    x = origin[0] + (np.arange(width) + 0.5) * step[0]
    for start in range(0, height, PROJECTIVE_CHUNK_ROWS):
        stop = min(start + PROJECTIVE_CHUNK_ROWS, height)
        y = origin[1] + (np.arange(start, stop) + 0.5) * step[1]
        yield slice(start, stop), np.stack(np.meshgrid(x, y), axis=-1)


def premultiplied_rgba(rgba):
    """Premultiply a copy, preserving the original transparent RGB."""
    source = np.array(rgba, dtype=np.float32, copy=True)
    if source.ndim != 3 or source.shape[2] != 4 or not source.size:
        raise ValueError("The source must contain RGBA pixels")
    source[..., :3] *= source[..., 3:4]
    return source


def sample_rgba(source, source_points):
    """Bilinearly sample top-down RGBA at image-boundary coordinates."""
    from scipy.ndimage import map_coordinates

    source = np.asarray(source, dtype=np.float32)
    points = np.asarray(source_points, dtype=np.float64)
    if source.ndim != 3 or source.shape[2] != 4:
        raise ValueError("The source must contain RGBA pixels")
    if points.shape[-1] != 2:
        raise ValueError("Sample points must contain X and Y")
    height, width = source.shape[:2]
    x, y = points.reshape(-1, 2).T
    valid = (x >= 0) & (x <= width) & (y >= 0) & (y <= height)
    # SciPy samples pixel centers in row, column order.
    coordinates = np.stack((y - 0.5, x - 0.5))
    coordinates[:, ~valid] = 0
    sampled = np.empty((x.size, 4), dtype=np.float64)
    for channel in range(4):
        map_coordinates(source[..., channel], coordinates, output=sampled[:, channel],
                        order=1, mode="nearest")
    sampled[~valid] = 0.0
    return sampled.reshape((*points.shape[:-1], 4))


def straight_rgba(premultiplied):
    """Convert premultiplied RGBA and bleed edge RGB into transparent pixels."""
    rgba = np.asarray(premultiplied, dtype=np.float32).copy()
    alpha = rgba[..., 3]
    visible = alpha > 1e-8
    rgb = rgba[..., :3]
    if visible.all():
        rgb /= alpha[..., None]
        return rgba
    np.divide(rgb, alpha[..., None], out=rgb, where=visible[..., None])
    rgba[~visible] = 0.0
    if rgba.ndim != 3:
        return rgba
    # Prefer axial neighbors, then diagonals. Only original colors may spread.
    unfilled = ~visible
    spans = {-1: slice(None, -1), 0: slice(None), 1: slice(1, None)}
    for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1),
                   (-1, -1), (-1, 1), (1, -1), (1, 1)):
        source = spans[dy], spans[dx]
        target = spans[-dy], spans[-dx]
        candidates = unfilled[target] & visible[source]
        rgb[target][candidates] = rgb[source][candidates]
        unfilled[target][candidates] = False
    return rgba


def warp_projective_pixels(premultiplied, quad, output_size):
    """Sample a top-down premultiplied source into top-down straight RGBA."""
    output_width, output_height = (int(value) for value in output_size)
    if min(output_width, output_height) <= 0:
        raise ValueError("Projective output dimensions must be positive")
    target = ((0, 0), (output_width, 0), (output_width, output_height), (0, output_height))
    output_to_source = homography_from_points(target, quad)
    output = np.zeros((output_height, output_width, 4), dtype=np.float32)
    for rows, points in pixel_center_blocks(output_width, output_height):
        mapped = transform_homography(points, output_to_source)
        output[rows] = sample_rgba(premultiplied, mapped)

    return straight_rgba(output)
