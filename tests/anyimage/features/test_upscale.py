from types import SimpleNamespace
from unittest.mock import patch

import bpy
import numpy as np
import pytest

from anyimage.common.image import image_pixels
from anyimage.features.upscale import Upscale
from tests.support.blender import BlenderTestCase
from tests.support.image_texture import image_job_state, next_call, resume_job


class UpscaleOperatorTest(BlenderTestCase):
    def test_upscale_operator_opens_setup_when_required_ai_is_missing(self):
        expected = {"CANCELLED"}
        operator = self.upscale.Upscale()
        with patch(
            "anyimage.common.ai.invoke_ai_setup_if_needed",
            return_value=expected,
        ) as setup:
            result = operator.invoke(None, None)

        setup.assert_called_once_with(operator, "REALESRGAN_GENERAL_WDN_X4V3")
        self.assertIs(result, expected)

    def test_upscale_operator_runs_immediately_when_ai_is_ready(self):
        operator = self.upscale.Upscale()
        context = object()
        expected = {"FINISHED"}
        with (
            patch(
                "anyimage.common.ai.invoke_ai_setup_if_needed",
                return_value=None,
            ),
            patch.object(
                operator,
                "execute",
                return_value=expected,
            ) as execute,
        ):
            result = operator.invoke(context, None)

        execute.assert_called_once_with(context)
        self.assertIs(result, expected)
        self.assertNotIn("REGISTER", operator.bl_options)


@pytest.mark.parametrize("shared,floating", [(False, False), (True, False), (False, True)])
def test_upscale_result_replacement_undo_restores_source(tmp_path, shared, floating):
    source = bpy.data.images.new("Upscale undo source", width=8, height=8, alpha=True, float_buffer=floating)
    source.colorspace_settings.name = "sRGB"
    source.pixels.foreach_set(np.ones(8 * 8 * 4, dtype=np.float32))
    source.pack()
    owner = bpy.data.objects.new("Upscale undo owner", None)
    owner.empty_display_type = "IMAGE"
    owner.data = source
    bpy.context.scene.collection.objects.link(owner)
    other = owner.copy() if shared else None
    if other:
        bpy.context.scene.collection.objects.link(other)
    owner_name, source_name = owner.name, source.name
    other_name = other.name if other else None
    path = tmp_path / "upscale.npy"
    np.save(path, np.full((16, 16, 4), (32, 64, 96, 128), np.uint8)[None])
    bpy.context.preferences.edit.use_global_undo = True
    try:
        bpy.ops.ed.undo_push(message="Before Upscale")
        operator = image_job_state(Upscale)
        with (
            patch("anyimage.features.upscale.model_job_parameters", side_effect=lambda model: {"model": model}),
            patch("anyimage.features.upscale.prepare_still", return_value=None),
        ):
            operator.bind(SimpleNamespace(object=owner, scene=bpy.context.scene))
            steps = operator.run()
            next_call(steps)
        source.alpha_mode = "CHANNEL_PACKED"
        source.pixels[0] = .25
        source.update()
        before = image_pixels(source)

        list(resume_job(steps, SimpleNamespace(file=lambda _: path)))
        assert tuple(owner.data.size) == (16, 16)
        assert owner.data.is_float == floating
        assert owner.data.alpha_mode == "CHANNEL_PACKED"
        assert bpy.ops.ed.undo() == {"FINISHED"}
        restored = bpy.data.objects[owner_name].data
        assert tuple(restored.size) == (8, 8)
        assert restored.alpha_mode == "CHANNEL_PACKED" and restored.colorspace_settings.name == "sRGB"
        if floating:
            np.testing.assert_allclose(image_pixels(restored), before, rtol=8e-5, atol=2e-6)
        else:
            np.testing.assert_array_equal(image_pixels(restored), before)
    finally:
        if other_name:
            bpy.data.objects.remove(bpy.data.objects[other_name], do_unlink=True)
        bpy.data.objects.remove(bpy.data.objects[owner_name], do_unlink=True)
        bpy.data.images.remove(bpy.data.images[source_name])
