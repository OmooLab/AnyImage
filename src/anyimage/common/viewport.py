"""View3D projection, image tool context, and overlay drawing."""

import math

import bpy

from ..preferences import addon_preferences
from . import polygon as polygon_geometry
from .image import image_empty_bounds, is_image_empty
from .selection import ImageEditWarning

MIN_PATH_DISTANCE = 2.0


def configure_viewport_shading(view_layer, area, *, use_scene_world=False):
    """Show the result only if the invoking viewport is still visible."""
    context = bpy.context
    if area is None or context.view_layer != view_layer:
        return
    if not context.screen or area not in context.screen.areas[:] or area.type != "VIEW_3D":
        return
    if not getattr(addon_preferences(context), "auto_material_preview", True):
        return
    shading = area.spaces.active.shading
    if shading.type in {"SOLID", "WIREFRAME"}:
        shading.type = "MATERIAL"
    if use_scene_world:
        if shading.type == "RENDERED":
            shading.use_scene_world_render = True
        else:
            shading.use_scene_world = True


def start_tool_overlay(operator, context):
    """Bind the tool overlay to the viewport where the gesture started."""
    operator._area_pointer = context.area.as_pointer()
    operator._region_pointer = context.region.as_pointer()

    def draw():
        if drawing_in_region(operator._area_pointer, operator._region_pointer):
            operator._draw_overlay()

    try:
        operator._handle = bpy.types.SpaceView3D.draw_handler_add(draw, (), "WINDOW", "POST_PIXEL")
        context.window_manager.modal_handler_add(operator)
        context.area.tag_redraw()
    except Exception:
        operator._finish(context)
        raise
    return {"RUNNING_MODAL"}


def finish_tool_overlay(operator, context):
    if operator._handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(operator._handle, "WINDOW")
        operator._handle = None
    context.workspace.status_text_set(None)
    redraw_area(context)


def redraw_area(context):
    area = getattr(context, "area", None)
    tag_redraw = getattr(area, "tag_redraw", None)
    if tag_redraw is not None:
        tag_redraw()


def simplify_screen_path(path):
    pixels = []
    for point in path:
        point = (float(point[0]), float(point[1]))
        if not pixels or math.dist(point, pixels[-1]) >= MIN_PATH_DISTANCE:
            pixels.append(point)
    return pixels


def screen_path_to_image_pixels(
    path,
    view_region,
    view3d,
    matrix_world,
    local_bounds,
    image_size,
    *,
    simplify=True,
):
    from bpy_extras import view3d_utils

    inverse = matrix_world.inverted()
    inverse_direction = inverse.to_3x3()
    x_min, x_max, y_min, y_max = local_bounds
    image_width, image_height = image_size
    local_width = x_max - x_min
    local_height = y_max - y_min
    pixels = []
    screen_points = simplify_screen_path(path) if simplify else path
    for point in screen_points:
        ray_origin = inverse @ view3d_utils.region_2d_to_origin_3d(view_region, view3d, point)
        ray_direction = inverse_direction @ view3d_utils.region_2d_to_vector_3d(view_region, view3d, point)
        if abs(ray_direction.z) <= 1e-10:
            raise ValueError("The Image Empty is edge-on to the current view")
        distance = -ray_origin.z / ray_direction.z
        local = ray_origin + ray_direction * distance
        pixels.append(
            (
                (local.x - x_min) * image_width / local_width,
                (y_max - local.y) * image_height / local_height,
            )
        )
    return pixels


def drawing_in_region(area_pointer, region_pointer):
    area = getattr(bpy.context, "area", None)
    region = getattr(bpy.context, "region", None)
    return (
        area is not None
        and region is not None
        and area.as_pointer() == area_pointer
        and region.as_pointer() == region_pointer
    )


def report_image_edit_exception(operator, error):
    level = "WARNING" if isinstance(error, ImageEditWarning) else "ERROR"
    operator.report({level}, str(error))


def image_edit_poll(context):
    return context.area is not None and context.area.type == "VIEW_3D"


def clicked_image_source(context, event):
    """Hit-test the selected image rectangle without changing object selection."""
    try:
        source = active_image_edit_source(context)
        (x, y), = screen_path_to_image_pixels(
            [mouse_position(event)], context.region, context.region_data, source.matrix_world,
            image_empty_bounds(source), (1, 1),
        )
    except ValueError:
        return None
    return source if 0 <= x <= 1 and 0 <= y <= 1 else None


def active_image_edit_source(context):
    """Return the selected active Image Empty used by image edit tools."""
    source_object = context.active_object
    if not is_image_empty(source_object) or source_object not in context.selected_objects:
        raise ImageEditWarning("Select an active Image Empty to use an Image tool")
    return source_object


def active_view3d_tool_id(context):
    tools = getattr(getattr(context, "workspace", None), "tools", None)
    from_mode = getattr(tools, "from_space_view3d_mode", None)
    if not callable(from_mode):
        return None
    try:
        tool = from_mode(getattr(context, "mode", "OBJECT"), create=False)
    except (RuntimeError, TypeError):
        return None
    return getattr(tool, "idname", None)


def tool_cancelled(context, event, tool_id):
    """Cancel on Escape or when a different workspace tool takes over."""
    active = active_view3d_tool_id(context)
    return (active is not None and active != tool_id) or (event.type == "ESC" and event.value == "PRESS")


def mouse_position(event):
    return float(event.mouse_region_x), float(event.mouse_region_y)


def draw_overlay_geometry(kind, vertices, color):
    import gpu
    from gpu_extras.batch import batch_for_shader

    if not len(vertices):
        return
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    batch = batch_for_shader(shader, kind, {"pos": vertices})
    gpu.state.blend_set("ALPHA")
    try:
        if kind != "TRIS":
            gpu.state.line_width_set(1.0)
        shader.bind()
        shader.uniform_float("color", color)
        batch.draw(shader)
    finally:
        gpu.state.blend_set("NONE")


def draw_selection_polygon(vertices):
    """Draw a simple selection with translucent fill and a dashed perimeter."""
    if len(vertices) > 2:
        triangles = polygon_geometry.triangulated_polygon_vertices(vertices)
        draw_overlay_geometry("TRIS", triangles, (1.0, 1.0, 1.0, 0.16))
        vertices = (*vertices, vertices[0])
    lines = polygon_geometry.dashed_line_segments(vertices)
    draw_overlay_geometry("LINES", lines, (1.0, 1.0, 1.0, 0.9))


def rectangle_screen_path(start, end):
    x0, y0 = start
    x1, y1 = end
    if abs(x1 - x0) < 2.0 or abs(y1 - y0) < 2.0:
        return ()
    left, right = sorted((float(x0), float(x1)))
    bottom, top = sorted((float(y0), float(y1)))
    return ((left, top), (right, top), (right, bottom), (left, bottom))


def draw_polygon_outline(vertices, color):
    draw_overlay_geometry("LINE_STRIP", (*vertices, vertices[0]), color)
