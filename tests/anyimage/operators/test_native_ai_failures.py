from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import bpy
import numpy as np
import pytest

from anyimage.operators import ai_setup
from anyimage.operators import convert_to_panorama as panorama
from anyimage.operators import depth_plane as conversion


def test_native_server_controls_are_disabled_during_migration():
    from anyimage.runtime import runtime

    classes = runtime.operator_classes()
    for operator in classes:
        bpy.utils.register_class(operator)
    try:
        with patch.object(runtime, "state", return_value="MIGRATING"):
            for action in ("start_server", "stop_server", "restart_server"):
                assert not getattr(bpy.ops.anyimage, action).poll()
            assert bpy.ops.anyimage.open_server_log.poll()
    finally:
        for operator in reversed(classes):
            bpy.utils.unregister_class(operator)


@pytest.mark.parametrize("module,operator,plane_type", [
    (conversion, conversion.ConvertToDepthPlane, "DEPTH"),
    (conversion, conversion.ConvertToReliefPlane, "RELIEF"),
    (panorama, panorama.ConvertToPanorama, None),
])
def test_geometry_job_caps_hdr_before_submission_and_cleans_failed_input(module, operator, plane_type, monkeypatch, capfd):
    from anyimage.common import ai
    from anyimage.runtime import runtime

    reason = "Geometry generation failed"
    inputs = []

    def reject(job_type, parameters, **kwargs):
        path = Path(parameters["input"])
        assert (path.parent / "color.exr").is_file()
        assert "max_input_size" not in parameters
        assert parameters["resolution_level"] == 2
        assert parameters["model"] == "MOGE3_VITL" and parameters["refine_steps"] == 3
        assert parameters.get("plane_type") == plane_type
        rgba = np.load(path)
        assert rgba.dtype == np.float32
        assert rgba.shape == ((2, 3, 4) if plane_type else (1, 2, 4))
        assert parameters.get("output_size") == ((4, 3) if plane_type else None)
        np.testing.assert_allclose(rgba[-1, -1], (0.9063, 0.9063, 0.9063, .5), atol=.06)
        (path.parent / "partial.npy").touch()
        inputs.append(path)
        raise RuntimeError(reason)

    monkeypatch.setattr(runtime, "submit", reject)
    monkeypatch.setattr(ai, "require_environment", lambda: None)
    monkeypatch.setattr(ai, "require_model", lambda model: None)
    monkeypatch.setattr(module, "configured_max_ai_input_size", lambda context: 3)
    monkeypatch.setattr(ai, "configured_model", lambda name, preferences: "MOGE3_VITL")
    monkeypatch.setattr(ai, "addon_preferences", lambda context: SimpleNamespace(geometry_resolution_level=2, geometry_refine_steps=3))
    monkeypatch.setattr(operator, "poll", classmethod(lambda cls, context: True))
    monkeypatch.setattr(module, "invoke_ai_setup_if_needed", lambda _operator: None)
    owner = bpy.data.objects.new("Native validation source", None)
    image = bpy.data.images.new("Native validation image", width=4, height=3, alpha=True, float_buffer=True)
    image.alpha_mode = "PREMUL"
    pixels = np.full((3, 4, 4), 2, dtype=np.float32)
    pixels[..., 3] = 0.5
    pixels[-1, 0] = 0
    image.pixels.foreach_set(pixels.ravel())
    owner.empty_display_type = "IMAGE"
    owner.data = image
    bpy.context.collection.objects.link(owner)
    bpy.context.view_layer.objects.active = owner
    bpy.utils.register_class(operator)
    try:
        action = getattr(bpy.ops.anyimage, operator.bl_idname.split(".")[1])
        with pytest.raises(RuntimeError) as error:
            action()
        assert str(error.value).strip() == f"Error: {reason}"
        assert "Traceback" not in capfd.readouterr().err
        assert len(inputs) == 1 and not inputs[0].parent.exists()
        assert owner.data == image
    finally:
        bpy.utils.unregister_class(operator)
        bpy.data.objects.remove(owner, do_unlink=True)
        bpy.data.images.remove(image)


def test_native_setup_operator_preserves_plain_error(capfd):
    with (
        patch.object(ai_setup.runtime, "state", return_value="UNAVAILABLE"),
        patch.object(ai_setup.runtime, "setup", side_effect=RuntimeError("Setup unavailable")),
    ):
        classes = (*ai_setup.runtime.operator_classes(), ai_setup.SetupAIServer)
        for cls in classes:
            bpy.utils.register_class(cls)
        try:
            with pytest.raises(RuntimeError) as error:
                bpy.ops.anyimage.setup_ai_server(location="D:/", use_mirror=False)
            assert str(error.value).strip() == "Error: Setup unavailable"
            assert "Traceback" not in capfd.readouterr().err
        finally:
            for cls in reversed(classes):
                bpy.utils.unregister_class(cls)
