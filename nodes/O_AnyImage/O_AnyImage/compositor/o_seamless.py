from bpy.types import CompositorNodeTree
from omoonodes import geometry as g, compositor as c, TreeBuilder
from omoonodes.builder import BaseNode, CustomCompositorGroup


class OSeamless(CustomCompositorGroup):
    _name = "O Seamless"
    _color_tag = "FILTER"

    def _build_group(self, tree: TreeBuilder[CompositorNodeTree]) -> None:
        image = tree.inputs.color("Image", (0.0, 0.0, 0.0, 1.0), hide_value=True)
        depth = tree.inputs.float("Depth", 0.0, hide_value=True)
        matte = tree.inputs.float("Matte", 1.0, min_value=0.0, max_value=1.0, hide_value=True)
        object_id = tree.inputs.color("ID", (0.0, 0.0, 0.0, 1.0), hide_value=True)
        transition_width = tree.inputs.float("Transition Width", 0.1, description="近似场景空间宽度，按相机深度换算为像素，受屏幕宽度上限约束。", min_value=0.0, max_value=0.2)
        strength = tree.inputs.float("Strength", 1.0, description="原图与过渡效果的混合强度。0 为原图，1 为完整效果。", min_value=0.0, max_value=1.0, subtype="FACTOR")
        with tree.inputs.panel("Options", default_closed=True):
            screen_width_limit = tree.inputs.float("Screen Width Limit", 5.0, description="过渡带在画面中的宽度上限，以画面对角线百分比表示。", min_value=0.01, max_value=10.0, subtype="PERCENTAGE")
            depth_tolerance = tree.inputs.float("Depth Tolerance", 0.1, description="允许的局部深度变化量，以场景单位表示。较低值更容易保留遮挡轮廓；零表示最严格。", min_value=0.0, max_value=100.0)
            depth_smoothing = tree.inputs.float("Depth Smoothing", 1.0, description="筛选遮挡轮廓前平滑深度差的范围，以画面对角线百分比表示。零使用未平滑的深度差。", min_value=0.0, max_value=100.0, subtype="PERCENTAGE")
        result = tree.outputs.color("Image", (0.0, 0.0, 0.0, 1.0))
        blend = tree.outputs.float("Blend")

        relative_to_pixel = c.RelativeToPixel.float(1.0, object_id, reference_dimension="Diagonal")
        radius = relative_to_pixel.o.float_value * (screen_width_limit * 0.01)
        width = (relative_to_pixel.o.float_value * (transition_width / depth)).min(radius)
        depth_blur = relative_to_pixel.o.float_value * (depth_smoothing * 0.01)
        edges, offset = build_contact_edges(tree, object_id, depth, matte, depth_tolerance, depth_blur)
        coverage = g.MapRange.float(c.Blur(image=edges, size=radius, type="Fast Gaussian"), from_max=1.0 / radius, clamp=True)
        pixels = c.ImageCoordinates(image=object_id).o.pixel - offset
        seeds = c.SetAlpha(image=pixels, alpha=g.Math.greater_than(edges, 0.001), type="Apply Mask")
        delta = c.Inpaint(image=seeds, size=radius).o.image - pixels
        weight = delta.length().map_range(width, 0.0) * coverage.o.result * strength * width.min(1.0)

        filtered = c.Blur.gaussian(image=image, size=(2.0, 2.0))
        filtered.node.label = "Prefilter reflected texture"
        displace = c.Displace(
            image=filtered,
            displacement=(delta * 2.0 - offset) * g.CombineXYZ(x=-1.0, y=-1.0),
            interpolation="Anisotropic",
        )
        displace.node.label = "Mirror across edge"
        reflected = g.Mix.color(0.5, image, displace, clamp_factor=True).o.result_color
        hole = c.SetAlpha(image=reflected, alpha=g.Math.less_than(edges, 0.001), type="Apply Mask")
        repaired = c.Inpaint(image=hole, size=2)
        repaired.node.label = "Repair center line"
        g.Mix.color(weight, image, repaired, clamp_factor=True).o.result_color >> result
        weight >> blend



def compare_neighbor(tree, object_id, x, y):
    translate = BaseNode(tree.add("CompositorNodeTranslate"))
    translate.node.interpolation = "NEAREST"
    translate.node.inputs["X"].default_value = x
    translate.node.inputs["Y"].default_value = y
    object_id >> translate.i.image
    different = g.Math.greater_than(g.VectorMath.distance(object_id, translate).o.value, 0.001).o.value
    weight = different * c.SeparateColor(image=translate).o.alpha
    direction = g.VectorMath.multiply((x, y, 0.0), different).o.vector
    return weight, direction


def build_contact_edges(tree, object_id, depth, matte, thickness, depth_blur):
    right, dx = compare_neighbor(tree, object_id, 1.0, 0.0)
    left, nx = compare_neighbor(tree, object_id, -1.0, 0.0)
    up, dy = compare_neighbor(tree, object_id, 0.0, 1.0)
    down, ny = compare_neighbor(tree, object_id, 0.0, -1.0)
    count = right + left + (up + down)
    expanded = BaseNode(tree.add("CompositorNodeDilateErode"))
    expanded.node.mode = "STEP"
    expanded.node.inputs["Size"].default_value = 1
    depth >> expanded.i.mask
    inside = BaseNode(tree.add("CompositorNodeDilateErode"))
    inside.node.mode = "STEP"
    inside.node.inputs["Size"].default_value = -2
    matte >> inside.i.mask
    slope = (abs(depth - expanded.o.mask) + depth * -0.002).map_range(from_max=thickness.max(0.001), interpolation_type="SMOOTHSTEP")
    radius = depth_blur.max(1.0)
    mix = g.Mix.float(depth_blur, slope, c.Blur(image=slope, size=radius, type="Fast Gaussian"), clamp_factor=True)
    valid = inside.o.mask * mix.o.result_float.map_range(1.0 / radius, 0.0, interpolation_type="SMOOTHSTEP")
    edges = g.Math.greater_than(count, 0.1).o.value * valid
    return edges, (dx + nx + (dy + ny)) / count


ASSET = OSeamless

ASSET_METADATA = {
    "description": "Mirror texture across nearby object boundaries selected by a matte.",
    "catalog_id": "00000000-0000-0000-0000-000000000000",
}
