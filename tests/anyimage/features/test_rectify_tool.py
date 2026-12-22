from anyimage.common import projective_image

from types import SimpleNamespace
from unittest.mock import Mock, patch
from tests.support.blender import BlenderTestCase
import bpy
import numpy as np
import pytest


@pytest.mark.parametrize("change", ["rename", "binding", "pixels", "colorspace", "alpha_mode"])
def test_rectify_preview_keeps_its_source_and_rejects_external_changes(change):
    from anyimage.common.image import image_content_signature, image_rgba
    from anyimage.features import rectify as operators

    bpy.ops.wm.read_factory_settings(use_empty=True)
    image = bpy.data.images.new("Rectify source", width=2, height=2, alpha=True)
    image.colorspace_settings.name = "sRGB"
    image.pixels.foreach_set(np.tile(np.array([0.2, 0.5, 0.8, 1.0], np.float32), 4))
    source = bpy.data.objects.new("Rectify Empty", None)
    source.empty_display_type = "IMAGE"
    source.data = image
    bpy.context.collection.objects.link(source)
    rgba = image_rgba(image)
    operator = SimpleNamespace(
        _source_object=source, _source_image=image, scene_frame=1,
        _source_premultiplied=operators._rectify_sampling_pixels(image, rgba),
        _source_signature=image_content_signature(image, rgba),
        source_object_name=source.name, corners=(0, 0, 2, 0, 2, 2, 0, 2),
        aspect_ratio=1.0, report=Mock(),
    )
    if change == "rename":
        source.name = "Renamed during preview"
    elif change == "binding":
        source.data = bpy.data.images.new("Replacement", width=2, height=2, alpha=True)
    elif change == "pixels":
        image.pixels[0] = 0.9
        image.update()
    elif change == "colorspace":
        image.colorspace_settings.name = "Non-Color"
    else:
        image.alpha_mode = "CHANNEL_PACKED"
    current = source.data
    before = image_rgba(current)
    result = operators.Rectify.execute(operator, bpy.context)
    if change == "rename":
        assert result == {"FINISHED"}
        assert operator.source_object_name == "Renamed during preview"
        np.testing.assert_array_equal(image_rgba(source.data), before)
    else:
        assert result == {"CANCELLED"}
        assert source.data == current
        np.testing.assert_array_equal(image_rgba(current), before)
    bpy.ops.wm.read_factory_settings(use_empty=True)


def test_rectify_uses_first_corner_frame_for_preview_and_confirmation(tmp_path, monkeypatch):
    from PIL import Image
    from anyimage.common.image import image_rgba, set_playback
    from anyimage.features import rectify as operators

    bpy.ops.wm.read_factory_settings(use_empty=True)
    for index, color in enumerate(("red", "blue"), 1):
        Image.new("RGBA", (8, 8), color).save(tmp_path / f"clip{index}.png")
    source = bpy.data.objects.new("Sequence", None)
    source.empty_display_type = "IMAGE"
    source.data = bpy.data.images.load(str(tmp_path / "clip1.png"))
    source.data.source = "SEQUENCE"
    bpy.context.collection.objects.link(source)
    set_playback(source, (1, 0, 2, False))
    context = SimpleNamespace(scene=bpy.context.scene, window_manager=Mock(), window=Mock(),
                              area=Mock(), region=SimpleNamespace(width=100, height=100), region_data=None)
    event = SimpleNamespace(mouse_x=0, mouse_y=0, mouse_region_x=0, mouse_region_y=0)
    operator = SimpleNamespace(_set_point_status=Mock(), _set_aspect_status=Mock(), report=Mock())
    monkeypatch.setattr(operators, "clicked_image_source", lambda *_: source)
    monkeypatch.setattr(operators, "start_tool_overlay", lambda *_: {"RUNNING_MODAL"})
    monkeypatch.setattr(operators, "screen_path_to_image_pixels", lambda points, *_: points)
    monkeypatch.setattr(operators, "create_preview_texture", lambda pixels: pixels)
    monkeypatch.setattr(operators, "PREVIEW_TEXTURE_SIZE", 8)

    context.scene.frame_set(2)
    assert operators.Rectify.invoke(operator, context, event) == {"RUNNING_MODAL"}
    context.scene.frame_set(1)
    operator._points.extend([(8, 0), (8, 8), (0, 8)])
    operators.Rectify._begin_aspect_preview(operator, context, event)
    np.testing.assert_allclose(operator._preview_texture[4, 4], (0, 0, 1, 1), atol=1e-6)
    assert operators.Rectify.execute(operator, context) == {"FINISHED"}
    np.testing.assert_allclose(image_rgba(source.data)[4, 4], (0, 0, 1, 1), atol=1/255)
    assert context.scene.frame_current == 1
    bpy.ops.wm.read_factory_settings(use_empty=True)


@pytest.mark.parametrize("floating,thin_line", [(False, False), (True, False), (False, True)])
def test_rectify_preview_and_confirm_use_the_same_linear_image(monkeypatch, floating, thin_line):
    from anyimage.common.color_space import linear_rgb_to_srgb, srgb_to_linear_rgb
    from anyimage.common.image import image_content_signature, image_rgba
    from anyimage.features import rectify as operators

    bpy.ops.wm.read_factory_settings(use_empty=True)
    image = bpy.data.images.new("Rectify", width=5, height=4, alpha=True, float_buffer=floating)
    rgba = np.ones((4, 5, 4), dtype=np.float32)
    rgba[:, ::2, :3] = .25
    if thin_line:
        rgba[1:, :, 3] = 0
        monkeypatch.setattr(operators, "PREVIEW_TEXTURE_SIZE", 1)
    image.pixels.foreach_set(rgba.ravel())
    source = bpy.data.objects.new("Rectify", None)
    source.empty_display_type = "IMAGE"
    source.data = image
    bpy.context.collection.objects.link(source)
    dark = image_rgba(image)[0, 0, 0]
    if not floating:
        dark = srgb_to_linear_rgb(dark)
    quad = ((0, 0), (4, 0), (4, 4), (0, 4))
    image_quad = np.asarray(quad) + (.5, 0)
    class PreviewOperator(SimpleNamespace):
        _modal_points = operators.Rectify._modal_points
        _modal_aspect = operators.Rectify._modal_aspect
        _update_aspect = operators.Rectify._update_aspect
        _begin_aspect_preview = operators.Rectify._begin_aspect_preview
        execute = operators.Rectify.execute

    operator = PreviewOperator(
        _source_object=source, _source_image=image, _source_signature=image_content_signature(image),
        _source_matrix=source.matrix_world.copy(), _points=list(quad[:3]), _phase="POINTS", scene_frame=1,
        _area_pointer=0, _region_pointer=0, _set_aspect_status=Mock(), _finish=Mock(),
        report=Mock(),
    )
    context = SimpleNamespace(region=SimpleNamespace(width=100, height=100), region_data=None,
                              window=Mock(), area=Mock(), scene=bpy.context.scene)
    event = SimpleNamespace(type="LEFTMOUSE", value="PRESS", mouse_x=0, mouse_y=4, mouse_region_x=0, mouse_region_y=4)
    monkeypatch.setattr(operators, "drawing_in_region", lambda *_: True)
    monkeypatch.setattr(operators, "screen_path_to_image_pixels", lambda *_: image_quad)
    monkeypatch.setattr(operators, "create_preview_texture", lambda pixels: pixels)
    assert operators.Rectify.modal(operator, context, event) == {"RUNNING_MODAL"}
    if thin_line:
        assert operator._preview_texture[..., 3].max() == 0
    else:
        np.testing.assert_allclose(operator._preview_texture[256, 0, :3], dark + (1 - dark) / 256, atol=1e-6)
    event.type, event.mouse_x, event.ctrl = "MOUSEMOVE", operator._aspect_anchor_x + 160, False
    assert operators.Rectify.modal(operator, context, event) == {"RUNNING_MODAL"}
    assert 1.5 < operator.aspect_ratio < 1.7
    event.type, event.ctrl = "LEFT_CTRL", True
    assert operators.Rectify.modal(operator, context, event) == {"RUNNING_MODAL"}
    assert operator.aspect_ratio == pytest.approx(16 / 9)
    event.value, event.mouse_x, event.ctrl = "RELEASE", operator._aspect_anchor_x, False
    assert operators.Rectify.modal(operator, context, event) == {"RUNNING_MODAL"}
    assert operator.aspect_ratio == pytest.approx(1)
    event.type, event.value = "LEFTMOUSE", "PRESS"
    assert operators.Rectify.modal(operator, context, event) == {"FINISHED"}
    if thin_line:
        assert tuple(source.data.size) == (4, 1)
    average = (1 + dark) * .5
    expected = average if floating else linear_rgb_to_srgb(average)
    np.testing.assert_allclose(image_rgba(source.data)[..., :3], expected, atol=1/255)
    bpy.ops.wm.read_factory_settings(use_empty=True)


class RectifyToolTest(BlenderTestCase):
    def test_concave_screen_selection_is_rejected_before_reading_pixels(self):
        operator = self.rectify.Rectify()
        operator._points = [(0, 0), (20, 0), (4, 4), (0, 20)]
        with patch.object(self.rectify, "read_rectify_source") as read:
            with self.assertRaisesRegex(ValueError, "convex"):
                operator._begin_aspect_preview(None, None)
        read.assert_not_called()

    def test_right_click_removes_corners_then_cancels_at_first_point(self):
        operator = self.rectify.Rectify()
        operator._phase = "POINTS"
        operator._points = [(0, 0), (10, 0)]
        operator._set_point_status = Mock()
        operator._finish = Mock()
        context = SimpleNamespace(area=Mock())
        event = SimpleNamespace(type="RIGHTMOUSE", value="PRESS")
        self.assertEqual(operator.modal(context, event), {"RUNNING_MODAL"})
        self.assertEqual(operator._points, [(0, 0)])
        self.assertEqual(operator.modal(context, event), {"CANCELLED"})
        operator._finish.assert_called_once_with(context)

    def test_rectify_rectifies_identity_pixels(self):
        import numpy as np

        top_down = np.arange(3 * 4 * 4, dtype=np.float32).reshape((3, 4, 4))
        top_down /= float(top_down.max())
        top_down[:, :, 3] = 1.0
        result = projective_image.warp_projective_pixels(
            top_down,
            ((0, 0), (4, 0), (4, 3), (0, 3)),
            (4, 3),
        )

        np.testing.assert_allclose(
            result,
            top_down,
            atol=1e-6,
        )


    def test_projective_sampling_keeps_outside_pixels_transparent(self):
        import numpy as np

        source = np.ones((2, 2, 4), dtype=np.float32)
        result = projective_image.warp_projective_pixels(
            source,
            ((-2, 0), (2, 0), (2, 2), (-2, 2)),
            (4, 2),
        )

        np.testing.assert_array_equal(result[:, :2, 3], 0.0)
        np.testing.assert_allclose(result[:, 1, :3], 1.0)
        np.testing.assert_allclose(result[:, 2:, 3], 1.0)


    def test_projective_sampling_uses_premultiplied_alpha(self):
        import numpy as np

        source = np.zeros((1, 2, 4), dtype=np.float32)
        source[0, 0] = (1.0, 0.0, 0.0, 1.0)
        source[0, 1] = (0.0, 1.0, 0.0, 0.0)
        sampled = projective_image.sample_rgba(
            projective_image.premultiplied_rgba(source),
            np.asarray([[[1.0, 0.5]]]),
        )
        straight = projective_image.straight_rgba(sampled)

        np.testing.assert_allclose(straight[0, 0], (1.0, 0.0, 0.0, 0.5))


    def test_transparent_edges_take_one_ring_of_color_in_neighbor_order(self):
        pixels = np.zeros((5, 5, 4), dtype=np.float32)
        pixels[1, 2] = (0.5, 0, 0, 0.5)
        pixels[2, 1] = (0, 1, 0, 1)
        result = projective_image.straight_rgba(pixels)
        np.testing.assert_array_equal(result[2, 2], (1, 0, 0, 0))
        np.testing.assert_array_equal(result[0, 3], (1, 0, 0, 0))
        np.testing.assert_array_equal(result[0, 4], (0, 0, 0, 0))

    def test_homography_rejects_degenerate_points(self):
        with self.assertRaisesRegex(ValueError, "degenerate"):
            projective_image.homography_from_points(
                ((0, 0), (1, 0), (2, 0), (3, 0)),
                ((0, 0), (1, 0), (1, 1), (0, 1)),
            )


    def test_rectify_preview_skips_cursor_at_last_clicked_point(self):
        points = ((10.0, 10.0), (80.0, 10.0), (70.0, 60.0))

        stationary = self.rectify.interactive_preview_polygon(
            points, points[-1]
        )
        moving = self.rectify.interactive_preview_polygon(
            points, (20.0, 70.0)
        )

        self.assertEqual(len(stationary), 3)
        self.assertEqual(len(moving), 4)


    def test_rectify_tightly_crops_alpha(self):
        import numpy as np

        top_down = np.zeros((4, 4, 4), dtype=np.float32)
        top_down[1:3, 1:3] = (0.2, 0.4, 0.6, 1.0)
        top_down[2, 1:3, 0] = 0.8
        result, placement_bounds = (
            self.rectify.extract_perspective_pixels(
                top_down,
                ((0, 0), (4, 0), (4, 4), (0, 4)),
                1.0,
            )
        )

        np.testing.assert_allclose(result, top_down[1:3, 1:3])
        self.assertEqual(placement_bounds, (1.0, 1.0, 3.0, 3.0))


    def test_rectify_rejects_non_convex_corners(self):
        with self.assertRaisesRegex(ValueError, "convex"):
            self.rectify.validate_perspective_quad(
                ((0, 0), (10, 0), (4, 4), (0, 10))
            )


    def test_rectify_corner_order_is_click_order_independent(self):
        import itertools

        import numpy as np

        corners = ((10, 20), (80, 15), (90, 70), (5, 75))
        ordered = self.rectify.canonical_perspective_quad(corners)
        for permutation in itertools.permutations(corners):
            np.testing.assert_allclose(
                self.rectify.canonical_perspective_quad(permutation),
                ordered,
            )


    def test_rectify_detects_source_image_overlap(self):
        overlaps = self.rectify.perspective_quad_overlaps_image

        self.assertFalse(overlaps(((20, 20), (30, 20), (30, 30), (20, 30)), (10, 10)))
        self.assertTrue(overlaps(((5, 5), (15, 5), (15, 15), (5, 15)), (10, 10)))
        self.assertTrue(overlaps(((-5, -5), (15, -5), (15, 15), (-5, 15)), (10, 10)))


    def test_rectify_limits_output_pixel_count(self):
        width, height = projective_image.projective_output_size(
            ((0, 0), (10000, 0), (10000, 10000), (0, 10000)),
            1.0,
        )

        self.assertLessEqual(
            width * height,
            projective_image.MAX_PROJECTIVE_OUTPUT_PIXELS,
        )


    def test_rectify_mouse_adjusts_preview_aspect_exponentially(self):
        adjust = self.rectify.aspect_ratio_from_mouse

        self.assertAlmostEqual(adjust(1.5, 240.0), 3.0)
        self.assertAlmostEqual(adjust(1.5, -240.0), 0.75)
        self.assertEqual(
            adjust(1.0, 100000.0),
            self.rectify.MAX_INTERACTIVE_ASPECT,
        )
        self.assertEqual(
            self.rectify.snapped_aspect_ratio(1.7),
            (16.0 / 9.0, "16 : 9"),
        )


    def test_rectify_uses_quad_edges_for_initial_aspect(self):
        ratio = self.rectify.perspective_quad_aspect(
            ((0, 0), (8, 0), (8, 4), (0, 4))
        )

        self.assertAlmostEqual(ratio, 2.0)


    def test_rectify_maps_crop_to_source_plane_bounds(self):
        bounds = self.rectify.perspective_placement_bounds(
            ((10, 20), (30, 20), (30, 40), (10, 40)),
            (100, 50),
            (-10, -5, 110, 55),
        )

        self.assertEqual(bounds, (8.0, 18.0, 32.0, 42.0))
