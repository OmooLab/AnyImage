import gc
import hashlib
import os
import weakref
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from server import model_catalog
from server.model_manager import ModelManager
from server.models import model_adapter, onnx_moge3
from server.models.onnx_runtime import OnnxResourceError


class Session:
    pass


def test_idle_server_unloads_models_and_allows_reload(tmp_path, models):
    from blendjob import JobServer

    server = JobServer("Unload models", root=tmp_path)
    manager = ModelManager(tmp_path)
    model = models["BEN3"]
    server.resource("model_manager")(lambda _: manager)
    manager.validation_errors["other"] = "Invalid file"
    try:
        with patch.object(model_adapter(model), "create_session", side_effect=lambda *_: Session()):
            previous = weakref.ref(manager.get_session(model, "cpu"))
            assert previous() is not None
            assert server.clear_resource("model_manager")
            assert previous() is None
            snapshot = server.resource_snapshot("model_manager")
            assert not any(snapshot["loaded"].values())
            assert snapshot["validation_errors"] == {"other": "Invalid file"}
            assert manager.get_session(model, "cpu") is not None
    finally:
        server.close()


@pytest.fixture
def models(tmp_path):
    content = b"verified"
    specs = {}
    for key, model in model_catalog.DOWNLOADABLE_MODELS.items():
        specs[key] = replace(model, files=tuple(
            (name, len(content), hashlib.sha256(content).hexdigest())
            for name, _size, _checksum in model.files
        ))
        for name, _size, _checksum in specs[key].files:
            path = tmp_path / model.directory_name / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
    return specs


def test_session_reuses_model_on_same_device(tmp_path, models):
    manager = ModelManager(tmp_path)
    model = models["BEN3"]
    with patch.object(model_adapter(model), "create_session", return_value=Session()) as create:
        first = manager.get_session(model, "directml")
        second = manager.get_session(model, "directml")
    assert first is second
    assert first is create.return_value
    assert manager.snapshot()["loaded"]["background"] == model.key
    create.assert_called_once_with(tmp_path / model.directory_name, "directml")
    manager.close()
    assert not any(manager.snapshot()["loaded"].values())


def test_switching_model_or_device_releases_previous_session_before_loading(tmp_path, models):
    manager = ModelManager(tmp_path)
    references = []

    def create(*args):
        assert all(ref() is None for ref in references)
        session = Session()
        references.append(weakref.ref(session))
        return session

    model = models["MOGE2_VITS_NORMAL"]
    with patch.object(model_adapter(model), "create_session", side_effect=create):
        manager.get_session(model, "cpu")
        manager.get_session(model, "directml")
        manager.get_session(models["MOGE2_VITB_NORMAL"], "directml")
    assert len(references) == 3


def test_cache_keeps_three_families_and_only_replaces_selected_family(tmp_path, models):
    manager = ModelManager(tmp_path)
    for key in ("BEN3", "MOGE2_VITS_NORMAL", "REALESRGAN_X4PLUS"):
        model = models[key]
        with patch.object(model_adapter(model), "create_session", side_effect=lambda *_: Session()):
            manager.get_session(model, "cpu")
    before = manager.snapshot()
    model = models["MOGE3_VITL"]
    with patch.object(model_adapter(model), "create_session", return_value=Session()):
        manager.get_session(model, "cpu")
    assert manager.snapshot()["loaded"] == {**before["loaded"], "geometry": "MOGE3_VITL"}


@pytest.mark.parametrize("key,error_type", [("BEN3", OnnxResourceError), ("MOGE2_VITS_NORMAL", MemoryError)])
def test_resource_failure_releases_failed_frames_before_retry(tmp_path, models, key, error_type):
    manager = ModelManager(tmp_path)
    refs = []
    attempts = []

    def create(*args):
        attempts.append(True)
        if len(attempts) == 1:
            partial_session = Session()
            refs.append(weakref.ref(partial_session))
            raise error_type("allocation failed")
        assert refs[0]() is None
        assert not any(manager.snapshot()["loaded"].values())
        return Session()

    model = models[key]
    with patch.object(model_adapter(model), "create_session", side_effect=create):
        manager.get_session(model, "cpu")
    assert len(attempts) == 2


def test_failed_moge3_refiner_releases_backbone_even_while_error_is_retained(tmp_path):
    refs = []

    def create(path, device):
        if path.name == "backbone.onnx":
            result = Session()
            refs.append(weakref.ref(result))
            return result
        raise OnnxResourceError("refiner allocation failed")

    with patch.object(onnx_moge3, "create_runtime_session", side_effect=create):
        with pytest.raises(OnnxResourceError) as error:
            onnx_moge3.create_session(tmp_path)
    gc.collect()
    assert error.value is not None
    assert refs[0]() is None


@pytest.mark.parametrize("error_type, attempts", ((OnnxResourceError, 2), (RuntimeError, 1)))
def test_load_failure_has_bounded_retries_and_preserves_unrelated_cache(tmp_path, models, error_type, attempts):
    manager = ModelManager(tmp_path)
    model = models["BEN3"]
    with patch.object(model_adapter(model), "create_session", return_value=Session()):
        manager.get_session(model, "cpu")
    model = models["MOGE3_VITL"]
    with patch.object(model_adapter(model), "create_session", side_effect=error_type("failed")) as create:
        with pytest.raises(error_type):
            manager.get_session(model, "cpu")
    assert create.call_count == attempts
    assert bool(manager.snapshot()["loaded"]["background"]) == (attempts == 1)
    assert manager.snapshot()["loaded"]["geometry"] is None


@pytest.mark.parametrize("key", ["BEN3", "BIREFNET_LITE"])
def test_ready_checks_every_declared_file_and_same_size_corruption(tmp_path, models, key):
    manager = ModelManager(tmp_path)
    model = models[key]
    for name, _, _ in model.files:
        path = manager.directory(model) / name
        path.unlink()
        assert not manager.ready(model)
        path.write_bytes(b"damaged!")
        assert not manager.ready(model)
        path.write_bytes(b"verified")
        assert manager.ready(model)


def test_verified_large_file_is_reused_until_identity_changes(tmp_path):
    content = b"a" * (1024 * 1024)
    spec = replace(model_catalog.BEN3, files=(("ben3.onnx", len(content), hashlib.sha256(content).hexdigest()),))
    manager = ModelManager(tmp_path)
    path = manager.directory(spec) / "ben3.onnx"
    path.parent.mkdir()
    path.write_bytes(content)
    os.utime(path, (1, 1))
    with patch.object(hashlib, "file_digest", wraps=hashlib.file_digest) as digest:
        assert manager.ready(spec)
        assert manager.ready(spec)
        assert digest.call_count == 1
        path.write_bytes(b"b" * len(content))
        assert not manager.ready(spec)


def test_corrupt_file_blocks_loading_and_repair_clears_only_its_state(tmp_path, models, monkeypatch):
    manager = ModelManager(tmp_path)
    model = models["BEN3"]
    other_model = models["MOGE2_VITS_NORMAL"]
    with patch.object(model_adapter(other_model), "create_session", return_value=Session()):
        other = manager.get_session(other_model, "cpu")
    path = manager.directory(model) / model.files[0][0]
    path.write_bytes(b"damaged!")
    with patch.object(model_adapter(model), "create_session") as create:
        with pytest.raises(RuntimeError, match="failed validation"):
            manager.get_session(model, "cpu")
        create.assert_not_called()
    assert model.key in manager.snapshot()["validation_errors"]
    assert manager.snapshot()["loaded"]["geometry"] == other_model.key

    def download(spec, directory, progress, check_cancelled, *, use_mirror):
        assert use_mirror is True
        path.write_bytes(b"verified")

    monkeypatch.setattr("server.model_manager.download_model", download)
    context = SimpleNamespace(progress=Mock(), check_cancelled=Mock())
    manager.download(context, model, use_mirror=True)
    assert not manager.snapshot()["validation_errors"]
    with patch.object(model_adapter(model), "create_session", return_value=Session()) as create:
        manager.get_session(model, "cpu")
        create.assert_called_once()
    assert manager.get_session(other_model, "cpu") is other


def test_repair_failure_keeps_validation_error_and_releases_target_session(tmp_path, models, monkeypatch):
    model = models["BEN3"]
    manager = ModelManager(tmp_path)
    with patch.object(model_adapter(model), "create_session", return_value=Session()):
        manager.get_session(model, "cpu")
    manager.validation_errors[model.key] = "Validation failed"
    monkeypatch.setattr("server.model_manager.download_model", Mock(side_effect=RuntimeError("network failed")))
    with pytest.raises(RuntimeError, match="network failed"):
        manager.download(SimpleNamespace(progress=Mock(), check_cancelled=Mock()), model, use_mirror=False)
    assert manager.snapshot()["loaded"]["background"] is None
    assert manager.snapshot()["validation_errors"][model.key] == "Validation failed"
    assert manager.ready(model)
