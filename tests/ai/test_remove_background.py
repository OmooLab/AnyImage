from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image
import pytest
from blendjob.server import JobCancelled

from server.jobs import remove_background
from server.model_manager import ModelManager
from server.models import model_adapter, onnx_ben2, onnx_birefnet
from tests.anyimage.server.support import FakeJobContext


@pytest.mark.parametrize("size", [1024, 2048])
def test_probability_alpha_keeps_transparency_and_source_dimensions(size):
    session = SimpleNamespace(
        get_inputs=lambda: [SimpleNamespace(name="image", shape=[1, 3, size, size])],
        get_outputs=lambda: [SimpleNamespace(name="alpha")],
    )
    mask = np.full((1, 1, size, size), 0.37, dtype=np.float32)
    with patch.object(onnx_birefnet, "run_session", return_value=[mask]) as run:
        result = onnx_birefnet.infer_alpha(session, Image.new("RGB", (31, 17), (64, 128, 192)))
    assert result.shape == (17, 31)
    assert result.dtype == np.float32
    np.testing.assert_allclose(result, 0.37, atol=1e-6)
    feed = run.call_args.args[2]["image"]
    np.testing.assert_allclose(feed[0, :, 0, 0], (np.array([64, 128, 192]) / 255 - [.485, .456, .406]) / [.229, .224, .225], atol=1e-6)


def test_ben2_restores_gradient_mask_with_sub_byte_precision():
    session = SimpleNamespace(
        get_inputs=lambda: [SimpleNamespace(name="input")],
        get_outputs=lambda: [SimpleNamespace(name="alpha")],
    )
    gradient = np.linspace(0.0, 1.0, 1024, dtype=np.float32)
    mask = np.broadcast_to(gradient, (1, 1, 1024, 1024))
    with patch.object(onnx_ben2, "run_session", return_value=[mask]) as run:
        result = onnx_ben2.infer_alpha(session, Image.new("RGB", (40, 20), (10, 20, 30)))
    tensor = run.call_args.args[2]["input"]
    assert tensor.shape == (1, 3, 1024, 1024)
    assert tensor.flags.c_contiguous and tensor.dtype == np.float32
    assert result.dtype == np.float32 and result.shape == (20, 40)
    assert result[:, 0].max() < result[:, -1].min()
    assert np.any(np.abs(result * 255 - np.rint(result * 255)) > 0.01)


def test_ben2_rejects_nonfinite_mask():
    session = SimpleNamespace(
        get_inputs=lambda: [SimpleNamespace(name="input")],
        get_outputs=lambda: [SimpleNamespace(name="alpha")],
    )
    with (
        patch.object(onnx_ben2, "run_session", return_value=[np.full((1, 1, 2, 2), np.nan)]),
        pytest.raises(RuntimeError, match="invalid alpha"),
    ):
        onnx_ben2.infer_alpha(session, Image.new("RGB", (2, 2)))


@pytest.mark.parametrize("checkpoint", [1, 2, 3])
def test_background_job_propagates_cancellation(tmp_path, checkpoint):
    path = tmp_path / "input.0001.npy"
    np.save(path, np.zeros((2, 2, 4), np.uint8))
    manager = Mock()
    manager.get_session.return_value = object()
    context = FakeJobContext(tmp_path / "job", "remove_background", manager)
    context.check_cancelled = Mock(
        side_effect=[None] * checkpoint + [JobCancelled("Job cancelled")],
    )
    with (
        patch.object(onnx_ben2, "infer_alpha", return_value=np.ones((2, 2))) as infer,
        pytest.raises(JobCancelled),
    ):
        remove_background(context, {
            "inputs": [str(path)], "model": "BEN2_BASE", "device": "cpu",
        })
    assert manager.get_session.call_count == 1
    assert infer.call_count == int(checkpoint > 2)
    assert list(context.directory.iterdir()) == []


@pytest.mark.parametrize("failure", ["cancel", "prediction", "sequence"])
def test_background_job_failure_does_not_write_result(tmp_path, failure):
    source = tmp_path / "input.0001.npy"
    np.save(source, np.zeros((2, 2, 4), np.uint8))
    context = FakeJobContext(tmp_path / "job", "remove_background")
    parameters = {"inputs": [str(source)], "model": "BEN2_BASE", "device": "cpu"}
    if failure == "sequence":
        frames = tmp_path / "frames"
        frames.mkdir()
        for i in (1, 2):
            Image.new("RGB", (2, 2)).save(frames / f"{i}.png")
        parameters["inputs"] = [str(frames / f"{i}.png") for i in (1, 2)]
        parameters["return_rgba"] = True

    def infer(*args, **kwargs):
        if failure == "prediction":
            raise RuntimeError("Prediction failed")
        context.check_cancelled = lambda: (_ for _ in ()).throw(RuntimeError("Cancelled"))
        return np.ones((2, 2), np.float32)

    with patch.object(onnx_ben2, "infer_alpha", side_effect=infer):
        with pytest.raises((RuntimeError, ValueError)):
            remove_background(context, parameters)
    assert not list(context.directory.iterdir())


@pytest.mark.parametrize("key", ["BIREFNET_LITE", "BEN2_BASE", "BIREFNET_HR_MATTING"])
def test_models_dispatch_keep_alpha(tmp_path, key):
    source = tmp_path / "source.0001.npy"
    np.save(source, np.full((5, 7, 4), (60, 120, 180, 128), np.uint8))
    manager = ModelManager(tmp_path / "models")
    context = FakeJobContext(tmp_path / "job", "remove_background", manager)
    adapter = model_adapter(key)
    parameters = {"inputs": [str(source)], "model": key, "device": "directml"}
    with patch.object(manager, "ready", return_value=True), patch.object(adapter, "create_session", return_value=object()) as create, patch.object(
        adapter, "infer_alpha", return_value=np.full((5, 7), .4, np.float32)
    ) as infer:
        remove_background(context, parameters)
    create.assert_called_once_with(manager.directory(key), "cpu" if key == "BIREFNET_HR_MATTING" else "directml")
    infer.assert_called_once()
    np.testing.assert_allclose(np.load(context.directory / "alpha.npy"), .4)
    manager.close()
    assert manager.snapshot()["loaded"]["background"] is None


def test_ben2_preserves_input_alpha_and_hides_transparent_rgb(tmp_path):
    path = tmp_path / "input.0001.npy"
    np.save(path, np.array([[(255, 0, 0, 0), (0, 255, 0, 128)]], dtype=np.uint8))
    alpha = np.full((1, 2), 128 / 255, np.float32)
    context = FakeJobContext(tmp_path / "job", "remove_background")
    with patch.object(onnx_ben2, "infer_alpha", return_value=alpha) as infer:
        result = remove_background(context, {"inputs": [str(path)], "model": "BEN2_BASE", "device": "cpu"})
    np.testing.assert_array_equal(infer.call_args.args[1].convert("RGB"), [[(0, 0, 0), (0, 255, 0)]])
    np.testing.assert_array_equal(np.load(context.directory / result["alpha"]), alpha[None])


def test_single_frame_sequence_keeps_rgb_and_rounds_alpha(tmp_path):
    path = tmp_path / "clip0001.png"
    Image.fromarray(np.array([[(255, 0, 0, 0), (0, 255, 0, 127)]], dtype=np.uint8)).save(path)
    context = FakeJobContext(tmp_path / "job", "remove_background")
    with patch.object(onnx_ben2, "infer_alpha", return_value=np.full((1, 2), .5, np.float32)):
        result = remove_background(context, dict(inputs=[str(path)], model="BEN2_BASE", device="cpu", return_rgba=True))
    assert result == {"rgba": "rgba.npy"}
    rgba = np.load(context.directory / result["rgba"])
    assert rgba.dtype == np.uint8
    np.testing.assert_array_equal(rgba, [[[(255, 0, 0, 0), (0, 255, 0, 64)]]])


def test_background_alpha_job_preserves_float_precision(tmp_path):
    path = tmp_path / "input.0001.npy"
    np.save(path, np.zeros((1, 2, 4), np.uint8))
    alpha = np.array([[0.123456, 0.987654]], dtype=np.float32)
    context = FakeJobContext(tmp_path / "result", "remove_background")
    with patch.object(onnx_ben2, "infer_alpha", return_value=alpha):
        result = remove_background(context, dict(inputs=[str(path)], model="BEN2_BASE", device="cpu"))
    assert result == {"alpha": "alpha.npy"}
    np.testing.assert_array_equal(np.load(context.directory / result["alpha"], allow_pickle=False), alpha[None])
    assert not list(context.directory.glob("*.png"))


def test_mismatched_frame_size_discards_partial_output(tmp_path):
    paths = [tmp_path / "a.npy", tmp_path / "b.npy"]
    for path, width in zip(paths, (3, 4)):
        np.save(path, np.zeros((2, width, 4), np.uint8))
    context = FakeJobContext(tmp_path / "job", "remove_background")
    inputs = list(map(str, paths))
    with patch.object(onnx_ben2, "infer_alpha", return_value=np.ones((2, 3), np.float32)) as infer:
        with pytest.raises(ValueError, match="Unexpected frame size"):
            remove_background(context, dict(inputs=inputs, model="BEN2_BASE", device="cpu"))
    infer.assert_called_once()
    assert not (context.directory / "alpha.npy").exists()
