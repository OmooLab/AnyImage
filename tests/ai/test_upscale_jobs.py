from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import pytest
from PIL import Image

import server
from server.jobs import upscale
from server.media.input import load_rgba_array
from server.models import onnx_upscale
from server.models.onnx_runtime import OnnxResourceError
from tests.anyimage.server.support import FakeJobContext


@pytest.mark.parametrize("key", [
    "REALESRGAN_GENERAL_WDN_X4V3", "HAT_GAN_X4_SHARPER", "REALESRGAN_X4PLUS",
])
def test_upscale_models_resize_prediction_then_restore_alpha(tmp_path, key):
    rng = np.random.default_rng(1)
    source = Image.fromarray(rng.integers(0, 256, (5, 7, 4), dtype=np.uint8))
    path = tmp_path / "source.0001.npy"
    np.save(path, np.asarray(source))
    prediction = Image.fromarray(rng.integers(0, 256, (20, 28, 3), dtype=np.uint8))
    context = FakeJobContext(tmp_path / "job", "upscale_image")
    with patch.object(onnx_upscale, "infer", return_value=prediction) as infer:
        result = upscale.run(context, {"inputs": [str(path)], "model": key, "device": "cpu"})
    np.testing.assert_array_equal(infer.call_args.args[1], source)
    assert infer.call_args.kwargs["tile_border"] == (48 if key == "HAT_GAN_X4_SHARPER" else 16)
    assert result == {"upscale": "upscale.npy"}
    output = np.load(context.directory / result["upscale"])
    assert output.dtype == np.uint8
    np.testing.assert_array_equal(output[0, ..., :3], prediction.resize((14, 10), Image.Resampling.LANCZOS))
    np.testing.assert_array_equal(
        output[0, ..., 3], source.getchannel("A").resize((14, 10), Image.Resampling.LANCZOS),
    )


def test_rgb_upscale_job_writes_one_image_and_reports_settings(tmp_path):
    path = tmp_path / "input.0001.npy"
    np.save(path, np.full((4, 4, 4), (10, 20, 30, 255), np.uint8))
    context = FakeJobContext(tmp_path / "job", "upscale_image")
    with patch.object(onnx_upscale, "infer", return_value=Image.new("RGB", (16, 16))) as infer:
        result = upscale.run(context, {
            "inputs": [str(path)], "model": "REALESRGAN_GENERAL_WDN_X4V3", "device": "cpu",
        })
    infer.assert_called_once()
    assert list(context.directory.iterdir()) == [context.directory / "upscale.npy"]
    output = np.load(context.directory / result["upscale"])
    assert output.dtype == np.uint8
    assert output.shape == (1, 8, 8, 4)
    assert np.all(output[..., 3] == 255)
    assert (
        "INFO", "Upscale model: REALESRGAN_GENERAL_WDN_X4V3",
    ) in context.logs


def test_upscale_resource_error_reaches_job_boundary(tmp_path):
    path = tmp_path / "input.0001.npy"
    np.save(path, np.zeros((8, 8, 4), np.uint8))
    manager = SimpleNamespace(get_session=lambda *_: (object(), 0.0), sessions=Mock())
    context = FakeJobContext(tmp_path / "job", "upscale_image", manager)
    with (
        patch.object(onnx_upscale, "infer", side_effect=OnnxResourceError("provider memory exhausted")),
        pytest.raises(OnnxResourceError, match="provider memory exhausted"),
    ):
        server.upscale_image(context, {
            "inputs": [str(path)], "model": "REALESRGAN_GENERAL_WDN_X4V3", "device": "directml",
        })
    assert list(context.directory.iterdir()) == []
    manager.sessions.close.assert_called_once_with()


def test_upscale_output_allocation_failure_clears_cache_at_job_boundary(tmp_path):
    path = tmp_path / "input.0001.npy"
    np.save(path, np.zeros((2, 2, 4), np.uint8))
    manager = SimpleNamespace(get_session=lambda *_: (object(), 0.0), sessions=Mock())
    context = FakeJobContext(tmp_path / "job", "upscale_image", manager)
    padded = np.zeros((256, 256, 3), dtype=np.uint8)
    with (
        patch.object(onnx_upscale, "_pad_source", return_value=padded),
        patch.object(np, "empty", side_effect=MemoryError),
        pytest.raises(RuntimeError, match="exceeded available system memory"),
    ):
        server.upscale_image(context, {
            "inputs": [str(path)], "model": "REALESRGAN_X4PLUS", "device": "cpu",
        })
    assert list(context.directory.iterdir()) == []
    manager.sessions.close.assert_called_once_with()


def test_upscale_reads_first_frame_once(tmp_path):
    path = tmp_path / "frame.0001.npy"
    rgba = np.full((3, 4, 4), (20, 30, 40, 128), np.uint8)
    np.save(path, rgba)
    parameters = dict(model="REALESRGAN_X4PLUS", device="cpu")
    parameters["inputs"] = [str(path)]
    context = FakeJobContext(tmp_path / "job", "upscale_image")
    with patch.object(onnx_upscale, "infer", return_value=Image.new("RGB", (16, 12))) as infer:
        with patch("server.media.frames.load_rgba_array", wraps=load_rgba_array) as load:
            result = upscale.run(context, parameters)
        load.assert_called_once()
    infer.assert_called_once()
    np.testing.assert_array_equal(infer.call_args.args[1], rgba)
    output = np.load(context.directory / result["upscale"])
    assert output.shape == (1, 6, 8, 4)
    assert np.all(output[..., 3] == 128)


def test_linear_upscale_keeps_float_precision_across_tiles(tmp_path):
    from tests.ai.test_model_upscale_onnx import FakeSession

    source = np.full((2, 225, 4), (.123456, .654321, .0025, .3333), np.float32)
    path = tmp_path / "input.0001.npy"
    np.save(path, source)
    models = SimpleNamespace(get_session=lambda *_: (FakeSession(), 0))
    context = FakeJobContext(tmp_path / "job", "upscale_image", models)
    result = upscale.run(context, {
        "inputs": [str(path)], "model": "REALESRGAN_GENERAL_WDN_X4V3", "device": "cpu",
    })
    output = np.load(context.directory / result["upscale"])
    assert output.dtype == np.float32
    np.testing.assert_allclose(output[0], source.repeat(2, 0).repeat(2, 1), atol=1e-6)


def test_hdr_shadow_chroma_keeps_model_luma_and_colored_shadows():
    source = np.array([[[.02, .02, .02], [.01, .02, .06], [.4, .4, .4]]], np.float32)
    rgb = np.array([[[.04, .02, .04], [.02, .03, .06], [.45, .4, .41]]], np.float32)
    original = rgb.copy()
    upscale.restore_shadow_chroma(rgb, source)
    luma = np.array([.2126, .7152, .0722])
    np.testing.assert_allclose(rgb @ luma, original @ luma, atol=1e-7)
    assert np.ptp(rgb[0, 0]) < 1e-7
    np.testing.assert_array_equal(rgb[:, 1:], original[:, 1:])


@pytest.mark.parametrize("job", ["upscale", "remove_background"])
def test_frame_order_and_progress(tmp_path, job):
    from server.jobs import remove_background
    from server.models import onnx_ben2

    paths = [tmp_path / "last.npy", tmp_path / "first.npy", tmp_path / "other.npy"]
    for index, path in enumerate(paths, 1):
        np.save(path, np.full((2, 2, 4), index, np.uint8))
    context = FakeJobContext(tmp_path / "job", job)
    context.progress = Mock()
    inputs = list(map(str, paths))
    if job == "upscale":
        with (
            patch.object(upscale, "model_adapter", wraps=upscale.model_adapter) as adapter,
            patch.object(onnx_upscale, "infer", side_effect=lambda _, image, **kw: image.convert("RGB")),
        ):
            upscale.run(context, dict(inputs=inputs, model="REALESRGAN_X4PLUS", device="cpu"))
        adapter.assert_called_once_with("REALESRGAN_X4PLUS")
        values = np.load(context.directory / "upscale.npy")[:, 0, 0, 0]
    else:
        with patch.object(onnx_ben2, "infer_alpha", side_effect=lambda _, image: np.asarray(image)[..., 0] / 255):
            remove_background.run(context, dict(inputs=inputs, model="BEN2_BASE", device="cpu"))
        values = np.load(context.directory / "alpha.npy")[:, 0, 0] * 255
    np.testing.assert_allclose(values, [1, 2, 3])
    progress = [call.args[0] for call in context.progress.call_args_list]
    assert progress == sorted(set(progress)) and progress[-1] == 1
