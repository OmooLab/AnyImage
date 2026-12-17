"""Project image planes and place the view-facing Frame result."""

import math

import numpy as np

from ...common.projective_image import homogeneous_points, limited_output_size
from ...common.polygon import clip_polygon_halfplanes


PROJECTIVE_RELATIVE_EPSILON = 1e-12


def image_frame_geometry(matrix_world, bounds):
    """Use the requested local image rectangle as an orthographic view."""
    from mathutils import Matrix

    left, right, bottom, top = bounds
    width, height = right - left, top - bottom
    center = ((left + right) / 2, (bottom + top) / 2, 0)
    matrix = matrix_world @ Matrix.Translation(center)
    view = np.linalg.inv(np.asarray(matrix, dtype=np.float64))
    projection = np.diag((2 / width, 2 / height, 1, 1)) @ view
    return projection, view, matrix, max(width, height)


def frame_source_projection(
    projection_matrix,
    view_matrix,
    matrix_world,
    bounds,
    region_size,
    *,
    perspective,
):
    """Return normalized image-plane transforms for one frozen view."""
    x_min, x_max, y_min, y_max = (float(value) for value in bounds)
    region_width, region_height = (float(value) for value in region_size)
    if min(x_max - x_min, y_max - y_min, region_width, region_height) <= 0.0:
        raise ValueError("The Image Empty projection is invalid")
    source_plane = np.asarray(
        (
            (x_max - x_min, 0.0, x_min),
            (0.0, y_min - y_max, y_max),
            (0.0, 0.0, 0.0),
            (0.0, 0.0, 1.0),
        ),
        dtype=np.float64,
    )
    world = np.asarray(matrix_world, dtype=np.float64)
    view = np.asarray(view_matrix, dtype=np.float64)
    source_to_world = world @ source_plane
    source_to_clip = np.asarray(projection_matrix, dtype=np.float64) @ source_to_world
    source_to_screen = np.stack(
        (
            0.5 * (source_to_clip[0] + source_to_clip[3]),
            0.5 * (source_to_clip[1] + source_to_clip[3]),
            source_to_clip[3],
        )
    )
    scale = float(np.max(np.abs(source_to_screen)))
    if not math.isfinite(scale) or scale <= 0.0:
        raise ValueError("The Image Empty projection is invalid")
    source_to_screen /= scale
    condition = float(np.linalg.cond(source_to_screen))
    if not math.isfinite(condition) or condition > 1.0 / np.finfo(np.float64).eps:
        raise ValueError("The Image Empty is edge-on to the current view")
    return {
        "origin_depth": -float(view[2] @ world[:, 3]),
        "perspective": bool(perspective),
        "region_size": (region_width, region_height),
        "screen_to_source": np.linalg.inv(source_to_screen),
        "source_to_screen": source_to_screen,
        "depth_plane": -(view[2] @ source_to_world),
        "source_to_world": source_to_world,
    }


def _projective_points(points, matrix):
    """Map points and return finite results plus per-point validity."""
    mapped = homogeneous_points(points) @ matrix.T
    magnitude = np.max(np.abs(mapped), axis=-1)
    valid = np.isfinite(magnitude) & (np.abs(mapped[..., 2]) > PROJECTIVE_RELATIVE_EPSILON * magnitude)
    result = np.full_like(mapped[..., :2], np.nan)
    np.divide(mapped[..., :2], mapped[..., 2:], out=result, where=valid[..., None])
    return result, valid


def frame_source_coordinates(source, screen_points):
    """Return normalized source coordinates, view depth, and validity."""
    screen = np.asarray(screen_points, dtype=np.float64) / source["region_size"]
    uv, valid = _projective_points(screen, source["screen_to_source"])
    depth = homogeneous_points(uv) @ source["depth_plane"]
    valid &= np.isfinite(depth) & np.all((uv >= 0.0) & (uv <= 1.0), axis=-1)
    if source["perspective"]:
        valid &= depth > 0.0
    return uv, depth, valid


def frame_source_overlap(source, frame_quad):
    """Clip the source plane before dividing its homogeneous projection."""
    frame = np.asarray(frame_quad, dtype=np.float64) / source["region_size"]
    left, bottom = frame.min(axis=0)
    right, top = frame.max(axis=0)
    x, y, w = source["source_to_screen"]
    boundaries = [x - left * w, right * w - x, y - bottom * w, top * w - y]
    if source["perspective"]:
        boundaries.insert(0, source["depth_plane"])
    polygon = clip_polygon_halfplanes(
        ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)), boundaries
    )
    if len(polygon) < 3:
        return ()
    screen, valid = _projective_points(polygon, source["source_to_screen"])
    if not np.all(valid):
        return ()
    screen *= source["region_size"]
    # Center the coordinates to avoid cancellation in a distant small polygon.
    centered = screen - screen[0]
    area = abs(np.sum(centered[:, 0] * np.roll(centered[:, 1], -1)
                      - centered[:, 1] * np.roll(centered[:, 0], -1))) * 0.5
    return tuple(map(tuple, screen)) if area > 1e-8 else ()


def polygon_centroid(polygon):
    """Return the area centroid of one non-degenerate screen polygon."""
    cross_sum = 0.0
    x_sum = 0.0
    y_sum = 0.0
    for first, second in zip(polygon, (*polygon[1:], polygon[0])):
        cross = first[0] * second[1] - second[0] * first[1]
        cross_sum += cross
        x_sum += (first[0] + second[0]) * cross
        y_sum += (first[1] + second[1]) * cross
    if abs(cross_sum) <= 1e-12:
        raise ValueError("Frame does not overlap the active Image Empty")
    return x_sum / (3.0 * cross_sum), y_sum / (3.0 * cross_sum)


def frame_output_size(frame_quad, region_size, max_resolution):
    """Choose output resolution from Frame pixels within the current Region."""
    frame_width = abs(float(frame_quad[1][0] - frame_quad[0][0]))
    frame_height = abs(float(frame_quad[0][1] - frame_quad[3][1]))
    region_width, region_height = (float(value) for value in region_size)
    maximum = float(max_resolution)
    if min(frame_width, frame_height, region_width, region_height, maximum) <= 0.0:
        raise ValueError("The Frame output dimensions must be positive")
    return limited_output_size(
        frame_width, frame_height, min(region_width, maximum), min(region_height, maximum)
    )


def view_facing_frame_geometry(corners, output_size):
    """Return a world matrix array and display size for frame-plane corners."""
    corners = np.asarray(corners, dtype=np.float64)
    if corners.shape != (4, 3) or not np.isfinite(corners).all():
        raise ValueError("The Frame view plane is invalid")
    top_left, top_right, _bottom_right, bottom_left = corners
    right = top_right - top_left
    up = top_left - bottom_left
    width = float(np.linalg.norm(right))
    height = float(np.linalg.norm(up))
    if min(width, height) <= 1e-10:
        raise ValueError("Draw a larger Frame")
    right /= width
    up /= height
    forward = np.cross(right, up)
    forward_length = float(np.linalg.norm(forward))
    if forward_length <= 1e-10:
        raise ValueError("The Frame view plane is invalid")
    forward /= forward_length
    matrix = np.identity(4, dtype=np.float64)
    matrix[:3, 0] = right
    matrix[:3, 1] = up
    matrix[:3, 2] = forward
    matrix[:3, 3] = corners.mean(axis=0)
    display_size = width if output_size[0] >= output_size[1] else height
    return matrix, display_size


def frame_result_transform(frame_quad, source_origin, region, view3d, output_size):
    """Return the view-facing object matrix and Image Empty display size."""
    from mathutils import Matrix
    from bpy_extras import view3d_utils

    corners = [view3d_utils.region_2d_to_location_3d(region, view3d, point, source_origin)
               for point in frame_quad]
    matrix, display_size = view_facing_frame_geometry(corners, output_size)
    return Matrix(matrix), display_size


def frame_depth_location(active_source, overlap_polygon, source_origin):
    """Return the world point whose view depth places the Frame result."""
    if not active_source["perspective"] or active_source["origin_depth"] > 0.0:
        return source_origin
    centroid = (polygon_centroid(overlap_polygon),)
    uv, _, valid = frame_source_coordinates(active_source, centroid)
    if not valid[0]:
        raise ValueError("The Frame result depth is invalid")
    world = active_source["source_to_world"] @ homogeneous_points(uv)[0]
    if not np.isfinite(world).all() or abs(world[3]) <= 1e-12:
        raise ValueError("The Frame result depth is invalid")
    return tuple(float(value) for value in world[:3] / world[3])
