from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import pytest
from PIL import Image
from blendjob.server import JobCancelled

import server
from server import functions
from server.media import load_rgba_array
from server.models import onnx_upscale
from server.models.onnx_runtime import OnnxResourceError
from tests.anyimage.server.support import FakeJobContext


@pytest.fixture
def session():
    model = Mock()
    model.get_providers.return_value = ["CPUExecutionProvider"]
    model.get_inputs.return_value = [SimpleNamespace(name="input")]
    model.get_outputs.return_value = [SimpleNamespace(name="output")]
    model.run.side_effect = lambda names, feeds: [np.repeat(np.repeat(feeds["input"], 4, axis=2), 4, axis=3)]
    return model


@pytest.mark.parametrize("width,height", [(1, 1), (7, 5), (321, 163)])
def test_wider_context_preserves_odd_and_small_images(session, width, height):
    pixels = np.random.default_rng(7).integers(0, 256, (height, width, 3), dtype=np.uint8)
    result = onnx_upscale.infer(session, Image.fromarray(pixels), tile_border=48)
    np.testing.assert_array_equal(result, np.repeat(np.repeat(pixels, 4, axis=0), 4, axis=1))


def test_infer_returns_raw_rgb_for_rgba_input(session):
    pixels = np.zeros((5, 7, 4), dtype=np.uint8)
    pixels[..., :3] = (10, 20, 30)
    pixels[..., 3] = np.arange(7, dtype=np.uint8) * 40
    result = onnx_upscale.infer(session, Image.fromarray(pixels))
    assert result.mode == "RGB"
    assert result.size == (28, 20)
    assert result.getpixel((0, 0)) == (10, 20, 30)
    names, feeds = session.run.call_args.args
    assert names == ["output"]
    assert feeds["input"].shape == (1, 3, 256, 256)


def test_tiles_use_reflected_context_at_outer_image_edges(session):
    pixels = np.zeros((5, 7, 3), dtype=np.uint8)
    pixels[..., 0] = np.arange(7, dtype=np.uint8) * 20
    onnx_upscale.infer(session, Image.fromarray(pixels))
    red = session.run.call_args.args[1]["input"][0, 0]
    np.testing.assert_allclose(red[16, 22:24], [120 / 255, 100 / 255])


def test_tiled_inference_releases_only_final_tile(session):
    with patch.object(onnx_upscale, "run_session", wraps=onnx_upscale.run_session) as run:
        result = onnx_upscale.infer(session, Image.new("RGB", (449, 225), (1, 2, 3)))
    assert result.size == (1796, 900)
    assert [call.kwargs["release_memory"] for call in run.call_args_list] == [False] * 5 + [True]
    assert session.run.call_args.args[1]["input"].shape == (1, 3, 256, 256)


def test_cancellation_stops_before_the_next_tile(session):
    cancel = Mock(side_effect=[None, JobCancelled("Job cancelled")])
    with pytest.raises(JobCancelled):
        onnx_upscale.infer(session, Image.new("RGB", (449, 225)), cancel_check=cancel)
    session.run.assert_called_once()


def test_provider_unicode_error_uses_shared_runtime_error(session):
    session.run.side_effect = UnicodeDecodeError("utf-8", bytes([196]), 0, 1, "invalid")
    with pytest.raises(RuntimeError, match="could not report why model execution failed.*may be exhausted"):
        onnx_upscale.infer(session, Image.new("RGB", (7, 5)))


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
        result = functions.upscale(context, {"inputs": [str(path)], "model": key, "device": "cpu"})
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
        result = functions.upscale(context, {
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
    manager = SimpleNamespace(get_session=lambda *_: object(), clear=Mock())
    context = FakeJobContext(tmp_path / "job", "upscale_image", manager)
    with (
        patch.object(onnx_upscale, "infer", side_effect=OnnxResourceError("provider memory exhausted")),
        pytest.raises(OnnxResourceError, match="provider memory exhausted"),
    ):
        server.upscale_image(context, {
            "inputs": [str(path)], "model": "REALESRGAN_GENERAL_WDN_X4V3", "device": "directml",
        })
    assert list(context.directory.iterdir()) == []
    manager.clear.assert_called_once_with()


def test_upscale_output_allocation_failure_clears_cache_at_job_boundary(tmp_path):
    path = tmp_path / "input.0001.npy"
    np.save(path, np.zeros((2, 2, 4), np.uint8))
    manager = SimpleNamespace(get_session=lambda *_: object(), clear=Mock())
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
    manager.clear.assert_called_once_with()


def test_upscale_reads_first_frame_once(tmp_path):
    path = tmp_path / "frame.0001.npy"
    rgba = np.full((3, 4, 4), (20, 30, 40, 128), np.uint8)
    np.save(path, rgba)
    parameters = dict(model="REALESRGAN_X4PLUS", device="cpu")
    parameters["inputs"] = [str(path)]
    context = FakeJobContext(tmp_path / "job", "upscale_image")
    with patch.object(onnx_upscale, "infer", return_value=Image.new("RGB", (16, 12))) as infer:
        with patch("server.media.load_rgba_array", wraps=load_rgba_array) as load:
            result = functions.upscale(context, parameters)
        load.assert_called_once()
    infer.assert_called_once()
    np.testing.assert_array_equal(infer.call_args.args[1], rgba)
    output = np.load(context.directory / result["upscale"])
    assert output.shape == (1, 6, 8, 4)
    assert np.all(output[..., 3] == 128)


def test_linear_upscale_keeps_float_precision_across_tiles(tmp_path, session):
    source = np.full((2, 225, 4), (.123456, .654321, .0025, .3333), np.float32)
    path = tmp_path / "input.0001.npy"
    np.save(path, source)
    models = SimpleNamespace(get_session=lambda *_: session)
    context = FakeJobContext(tmp_path / "job", "upscale_image", models)
    result = functions.upscale(context, {
        "inputs": [str(path)], "model": "REALESRGAN_GENERAL_WDN_X4V3", "device": "cpu",
    })
    output = np.load(context.directory / result["upscale"])
    assert output.dtype == np.float32
    np.testing.assert_allclose(output[0], source.repeat(2, 0).repeat(2, 1), atol=1e-6)


def test_hdr_shadow_chroma_keeps_model_luma_and_colored_shadows():
    source = np.array([[[.02, .02, .02], [.01, .02, .06], [.4, .4, .4]]], np.float32)
    rgb = np.array([[[.04, .02, .04], [.02, .03, .06], [.45, .4, .41]]], np.float32)
    original = rgb.copy()
    functions.restore_shadow_chroma(rgb, source)
    luma = np.array([.2126, .7152, .0722])
    np.testing.assert_allclose(rgb @ luma, original @ luma, atol=1e-7)
    assert np.ptp(rgb[0, 0]) < 1e-7
    np.testing.assert_array_equal(rgb[:, 1:], original[:, 1:])


@pytest.mark.parametrize("job", ["upscale", "remove_bg"])
def test_frame_order_and_progress(tmp_path, job):
    from server.functions import remove_bg
    from server.models import onnx_ben3

    paths = [tmp_path / "last.npy", tmp_path / "first.npy", tmp_path / "other.npy"]
    for index, path in enumerate(paths, 1):
        np.save(path, np.full((2, 2, 4), index, np.uint8))
    context = FakeJobContext(tmp_path / "job", job)
    context.progress = Mock()
    inputs = list(map(str, paths))
    if job == "upscale":
        with (
            patch.object(functions, "model_adapter", wraps=functions.model_adapter) as adapter,
            patch.object(onnx_upscale, "infer", side_effect=lambda _, image, **kw: image.convert("RGB")),
        ):
            functions.upscale(context, dict(inputs=inputs, model="REALESRGAN_X4PLUS", device="cpu"))
        adapter.assert_called_once_with(functions.UPSCALE_MODELS["REALESRGAN_X4PLUS"])
        values = np.load(context.directory / "upscale.npy")[:, 0, 0, 0]
    else:
        with patch.object(onnx_ben3, "infer_alpha", side_effect=lambda _, image: np.asarray(image)[..., 0] / 255):
            remove_bg(context, dict(inputs=inputs, model="BEN3", device="cpu"))
        context.progress.assert_any_call(0.12, "Loading {model}", model="BEN3")
        values = np.load(context.directory / "alpha.npy")[:, 0, 0] * 255
    np.testing.assert_allclose(values, [1, 2, 3])
    frames = [call.kwargs for call in context.progress.call_args_list if call.args[1] == "Frame {index}/{count}"]
    assert frames == [{"index": 1, "count": 3}, {"index": 2, "count": 3}]
    progress = [call.args[0] for call in context.progress.call_args_list]
    assert progress == sorted(set(progress)) and progress[-1] == 1
