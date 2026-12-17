"""Build the planar and relief geometry used by the Cutout mainline."""

import math
from dataclasses import dataclass

import bpy
import numpy as np

from ...preferences import addon_preferences, configured_min_cutout_relative_edge_length
from ...common.sampling import resample_grid
from ...common.selection import ImageEditWarning, SelectionMask, rasterize_selection_path, visible_pixel_bounds
from . import balloon
from .mesh import build_mesh


CUTOUT_ALPHA_THRESHOLD = 0.9


def metric_transform(world_metric):
    metric = np.asarray(world_metric, dtype=np.float64)
    if metric.shape != (2, 2):
        raise ValueError("The Image Empty has an invalid world transform")
    try:
        return np.linalg.cholesky(metric)
    except np.linalg.LinAlgError as error:
        raise ValueError("The Image Empty has a degenerate world transform") from error


@dataclass(frozen=True)
class BaseShape:
    vertices: np.ndarray
    faces: np.ndarray
    uv: np.ndarray
    balloon: np.ndarray
    mask: np.ndarray


def cutout_domain(mesh, bounds, transform, balloon_algorithm, world_z_scale):
    """Map the quality mesh into local coordinates and solve its height."""
    x_min, x_max, y_min, y_max = bounds
    pixels, planar_faces, boundary, pixel_components, mask = mesh
    image_height, image_width = mask.shape

    def pixel_to_local(points):
        return (x_min, y_max) + points * (x_max - x_min, y_min - y_max) / (image_width, image_height)

    local = pixel_to_local(pixels)
    planar = local @ transform
    # Only Teddy consumes individual component faces and contours.
    components = (
        (start, end, faces, pixel_to_local(contour) @ transform)
        for start, end, faces, contour in pixel_components
    )
    profile = balloon.balloon_profile(
        balloon_algorithm, planar, planar_faces, boundary, components
    )
    faces = planar_faces.copy()
    a, b, c = planar[faces].transpose(1, 0, 2)
    clockwise = np.cross(b - a, c - a) < 0
    faces[clockwise] = faces[clockwise, ::-1]
    uv = np.column_stack((pixels[:, 0] / image_width, 1.0 - pixels[:, 1] / image_height))
    local -= ((x_min + x_max) * 0.5, (y_min + y_max) * 0.5)
    vertices = np.column_stack((local[:, 0], np.zeros(len(local)), local[:, 1]))
    return BaseShape(vertices, faces, uv.astype(np.float32), profile / world_z_scale, mask)


def world_plane_metric(matrix_world):
    from mathutils import Vector

    linear = matrix_world.to_3x3()
    x = linear @ Vector((1.0, 0.0, 0.0))
    y = linear @ Vector((0.0, 1.0, 0.0))
    z = linear @ Vector((0.0, 0.0, 1.0))
    return ((x.dot(x), x.dot(y)), (x.dot(y), y.dot(y))), z.length


def effective_cutout_edge_length(context, bounds, edge_length, visible, metric):
    """Resolve target spacing in Blender world units from visible content bounds."""
    if not math.isfinite(edge_length) or edge_length <= 0:
        raise ValueError("Cutout edge length must be greater than zero")
    visible_bounds = visible_pixel_bounds(visible)
    if visible_bounds is None:
        raise ValueError("The Cutout selection contains no visible image pixels")
    left, top, right, bottom = visible_bounds
    width = (bounds[1] - bounds[0]) * (right - left) / visible.shape[1]
    height = (bounds[3] - bounds[2]) * (bottom - top) / visible.shape[0]
    longest = max(width * math.sqrt(metric[0][0]), height * math.sqrt(metric[1][1]))
    return max(
        float(edge_length),
        longest * configured_min_cutout_relative_edge_length(context),
    )


def visible_cutout_pixels(values, threshold):
    return (values > 0) & (values >= threshold)


def build_reference_mask(content_values, image_size, alpha_threshold):
    """Resample Cutout content into a boolean mask at Depth texture resolution."""
    values = np.asarray(content_values, dtype=np.float32)

    width, height = image_size
    if values.shape != (height, width):
        x = (np.arange(width) + 0.5) * (values.shape[1] / width) - 0.5
        y = (np.arange(height) + 0.5) * (values.shape[0] / height) - 0.5
        values = resample_grid(values[..., None], x, y)[..., 0]
    return visible_cutout_pixels(values, alpha_threshold)


def build_cutout_shape(
    context,
    source_object,
    edge_length,
    content_values,
    bounds,
    alpha_threshold=CUTOUT_ALPHA_THRESHOLD,
    fine_outline=False,
    report=None,
):
    values = np.asarray(content_values)
    if values.ndim != 2 or not values.size or not np.isfinite(values).all():
        raise ValueError("The Cutout Alpha must be a finite two-dimensional array")
    visible = visible_cutout_pixels(values, alpha_threshold)
    world_metric, world_z_scale = world_plane_metric(source_object.matrix_world)
    if world_z_scale <= 1e-10:
        raise ValueError("The Image Empty has a degenerate world transform")
    transform = metric_transform(world_metric)
    pixel_transform = np.diag(
        (
            (bounds[1] - bounds[0]) / visible.shape[1],
            -(bounds[3] - bounds[2]) / visible.shape[0],
        )
    ) @ transform

    effective_length = effective_cutout_edge_length(
        context, bounds, edge_length, visible, world_metric
    )
    if report is not None and effective_length > edge_length * (1 + 1e-6):
        units = context.scene.unit_settings
        label = bpy.utils.units.to_string(
            units.system if units.system != "NONE" else "METRIC",
            "LENGTH",
            effective_length * units.scale_length,
            precision=4,
        )
        report(
            {"INFO"},
            bpy.app.translations.pgettext_rpt("Effective Edge Length: {length}").format(
                length=label
            ),
        )
    preferences = addon_preferences(context)
    balloon_algorithm = getattr(preferences, "balloon_profile_algorithm", "POISSON")
    mesh = build_mesh(
        visible,
        effective_length,
        pixel_transform=pixel_transform,
        fine_outline=fine_outline,
        include_components=str(balloon_algorithm).upper() == "TEDDY",
    )
    return cutout_domain(mesh, bounds, transform, balloon_algorithm, world_z_scale)


def cutout_selection_mask(source_rgba, path, *, alpha_threshold=CUTOUT_ALPHA_THRESHOLD):
    """Use the full frame's opacity, optionally restricted to a polygon."""
    height, width = source_rgba.shape[:2]
    bounds = (0, 0, width, height)
    values = source_rgba[..., 3]
    if path is not None:
        selection = rasterize_selection_path((width, height), path, antialias=True)
        bounds = selection.bounds
        left, top, right, bottom = bounds
        values = values[top:bottom, left:right] * selection.values
    if not np.any(visible_cutout_pixels(values, alpha_threshold)):
        raise ImageEditWarning("The Cutout selection contains no visible image pixels")
    return SelectionMask(values, bounds)
