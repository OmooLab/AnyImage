from unittest.mock import Mock, patch

import numpy as np
from PIL import Image
import pytest
from blendjob.server import JobCancelled

from server.functions import remove_bg
from server.media import restore_alpha_mask
from server.model_catalog import BACKGROUND_MODELS
from server.model_manager import ModelManager
from server.models import model_adapter, onnx_ben3, onnx_birefnet
from tests.anyimage.server.support import FakeJobContext


def test_birefnet_normalizes_rgb_and_keeps_foreground_probability():
    session = object()
    mask = np.full((1, 1, 1024, 1024), .37, dtype=np.float32)
    with patch.object(onnx_birefnet, "run_session", return_value=[mask]) as run:
        result = onnx_birefnet.infer_alpha(session, Image.new("RGB", (31, 17), (64, 128, 192)))
    assert run.call_args.args[:2] == (session, ["alpha"])
    tensor = run.call_args.args[2]["image"]
    assert tensor.shape == (1, 3, 1024, 1024)
    assert tensor.flags.c_contiguous and tensor.dtype == np.float32
    expected = (np.array([64, 128, 192]) / 255 - [.485, .456, .406]) / [.229, .224, .225]
    np.testing.assert_allclose(tensor[0, :, 0, 0], expected, atol=1e-6)
    assert result.shape == (17, 31)
    assert result.dtype == np.float32
    np.testing.assert_allclose(result, .37, atol=1e-6)


def test_alpha_mask_clips_rounding_errors_and_rejects_invalid_probabilities():
    alpha = np.array([[-1e-7, 1.0000001]], dtype=np.float32)
    np.testing.assert_array_equal(restore_alpha_mask(alpha, (2, 1)), [[0, 1]])
    for value in (-.01, 1.01, np.nan):
        with pytest.raises(RuntimeError, match="Invalid foreground"):
            restore_alpha_mask(np.array([[value]], dtype=np.float32), (1, 1))


def test_ben3_selects_highest_score_without_rescaling_alpha():
    masks = np.zeros((1, 3, 1024, 1024), dtype=np.float32)
    masks[0, 1] = np.linspace(.2, .7, 1024, dtype=np.float32)
    scores = np.array([[-3., -1., -2.]], dtype=np.float32)
    session = object()
    with patch.object(onnx_ben3, "run_session", return_value=[masks, scores]) as run:
        result = onnx_ben3.infer_alpha(session, Image.new("RGB", (40, 20), (10, 20, 30)))
    assert run.call_args.args[:2] == (session, ["masks", "scores"])
    tensor = run.call_args.args[2]["images"]
    assert tensor.shape == (1, 3, 1024, 1024)
    assert tensor.flags.c_contiguous and tensor.dtype == np.float32
    np.testing.assert_allclose(tensor[0, :, 0, 0], np.array([10, 20, 30]) / 255)
    assert result.dtype == np.float32 and result.shape == (20, 40)
    np.testing.assert_allclose(result[0, [0, -1]], [.2, .7], atol=.01)
    assert np.any(np.abs(result * 255 - np.rint(result * 255)) > 0.01)


@pytest.mark.parametrize("invalid", ["scores", "shape"])
def test_ben3_rejects_invalid_predictions(invalid):
    masks = np.zeros((1, 3, 1024, 1024), dtype=np.float32)
    scores = np.zeros((1, 3), dtype=np.float32)
    if invalid == "scores":
        scores[0, 1] = np.nan
    else:
        masks = masks[:, :1]
    with (
        patch.object(onnx_ben3, "run_session", return_value=[masks, scores]),
        pytest.raises(RuntimeError, match="BEN3"),
    ):
        onnx_ben3.infer_alpha(object(), Image.new("RGB", (2, 2)))


@pytest.mark.parametrize("checkpoint", [1, 2, 3])
def test_background_job_propagates_cancellation(tmp_path, checkpoint):
    path = tmp_path / "input.0001.npy"
    np.save(path, np.zeros((2, 2, 4), np.uint8))
    manager = Mock()
    manager.get_session.return_value = object()
    context = FakeJobContext(tmp_path / "job", "remove_bg", manager)
    context.check_cancelled = Mock(
        side_effect=[None] * checkpoint + [JobCancelled("Job cancelled")],
    )
    with (
        patch.object(onnx_ben3, "infer_alpha", return_value=np.ones((2, 2))) as infer,
        pytest.raises(JobCancelled),
    ):
        remove_bg(context, {
            "inputs": [str(path)], "model": "BEN3", "device": "cpu",
        })
    assert manager.get_session.call_count == 1
    assert infer.call_count == int(checkpoint > 2)
    assert list(context.directory.iterdir()) == []


@pytest.mark.parametrize("failure", ["cancel", "prediction", "sequence"])
def test_background_job_failure_does_not_write_result(tmp_path, failure):
    source = tmp_path / "input.0001.npy"
    np.save(source, np.zeros((2, 2, 4), np.uint8))
    context = FakeJobContext(tmp_path / "job", "remove_bg")
    parameters = {"inputs": [str(source)], "model": "BEN3", "device": "cpu"}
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

    with patch.object(onnx_ben3, "infer_alpha", side_effect=infer):
        with pytest.raises((RuntimeError, ValueError)):
            remove_bg(context, parameters)
    assert not list(context.directory.iterdir())


@pytest.mark.parametrize("key, filename", [("BIREFNET_LITE", "model.onnx"), ("BEN3", "ben3.onnx")])
def test_background_job_loads_selected_graph_on_requested_device(tmp_path, key, filename):
    source = tmp_path / "source.0001.npy"
    np.save(source, np.full((5, 7, 4), (60, 120, 180, 128), np.uint8))
    manager = ModelManager(tmp_path / "models")
    context = FakeJobContext(tmp_path / "job", "remove_bg", manager)
    model = BACKGROUND_MODELS[key]
    adapter = model_adapter(model)
    parameters = {"inputs": [str(source)], "model": key, "device": "directml"}
    with (
        patch.object(manager, "ready", return_value=True),
        patch.object(adapter, "create_runtime_session", return_value=object()) as create,
        patch.object(adapter, "infer_alpha", return_value=np.full((5, 7), .4, np.float32)) as infer,
    ):
        remove_bg(context, parameters)
    create.assert_called_once_with(tmp_path / "models" / model.directory_name / filename, "directml")
    infer.assert_called_once()
    np.testing.assert_allclose(np.load(context.directory / "alpha.npy"), .4)
    manager.close()
    assert manager.snapshot()["loaded"]["background"] is None


def test_background_job_hides_transparent_rgb_and_returns_unmodified_float_mask(tmp_path):
    path = tmp_path / "input.0001.npy"
    np.save(path, np.array([[(255, 0, 0, 0), (0, 255, 0, 128)]], dtype=np.uint8))
    alpha = np.array([[0.123456, 0.987654]], dtype=np.float32)
    context = FakeJobContext(tmp_path / "job", "remove_bg")
    with patch.object(onnx_ben3, "infer_alpha", return_value=alpha) as infer:
        result = remove_bg(context, {"inputs": [str(path)], "model": "BEN3", "device": "cpu"})
    np.testing.assert_array_equal(infer.call_args.args[1], [[(0, 0, 0), (0, 255, 0)]])
    assert result == {"alpha": "alpha.npy"}
    np.testing.assert_array_equal(np.load(context.directory / result["alpha"], allow_pickle=False), alpha[None])
    assert not list(context.directory.glob("*.png"))


def test_single_frame_sequence_keeps_rgb_and_rounds_alpha(tmp_path):
    path = tmp_path / "clip0001.png"
    Image.fromarray(np.array([[(255, 0, 0, 0), (0, 255, 0, 127)]], dtype=np.uint8)).save(path)
    context = FakeJobContext(tmp_path / "job", "remove_bg")
    with patch.object(onnx_ben3, "infer_alpha", return_value=np.full((1, 2), .5, np.float32)):
        result = remove_bg(context, dict(inputs=[str(path)], model="BEN3", device="cpu", return_rgba=True))
    assert result == {"rgba": "rgba.npy"}
    rgba = np.load(context.directory / result["rgba"])
    assert rgba.dtype == np.uint8
    np.testing.assert_array_equal(rgba, [[[(255, 0, 0, 0), (0, 255, 0, 64)]]])


def test_mismatched_frame_size_discards_partial_output(tmp_path):
    paths = [tmp_path / "a.npy", tmp_path / "b.npy"]
    for path, width in zip(paths, (3, 4)):
        np.save(path, np.zeros((2, width, 4), np.uint8))
    context = FakeJobContext(tmp_path / "job", "remove_bg")
    inputs = list(map(str, paths))
    with patch.object(onnx_ben3, "infer_alpha", return_value=np.ones((2, 3), np.float32)) as infer:
        with pytest.raises(ValueError, match="Unexpected frame size"):
            remove_bg(context, dict(inputs=inputs, model="BEN3", device="cpu"))
    infer.assert_called_once()
    assert not (context.directory / "alpha.npy").exists()
