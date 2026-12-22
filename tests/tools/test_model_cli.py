import io
from unittest.mock import patch
from dataclasses import replace
from pathlib import Path

import pytest

from tools.models import cli as module


@pytest.mark.parametrize("command", ["prepare", "sync"])
def test_model_commands_prepare_all_before_upload(command):
    events = []
    with (
        patch("sys.argv", ["model", command]),
        patch.object(module, "prepare_model", side_effect=lambda model: events.append(model)),
        patch.object(module, "upload_models", side_effect=lambda: events.append("upload")),
    ):
        module.main()
    assert events == [*module.DOWNLOADABLE_MODELS.values(), *(["upload"] if command == "sync" else [])]


def test_prepare_failure_prevents_upload():
    with (
        patch("sys.argv", ["model", "sync"]),
        patch.object(module, "prepare_model", side_effect=RuntimeError("invalid model")),
        patch.object(module, "upload_models") as upload,
    ):
        with pytest.raises(RuntimeError, match="invalid model"):
            module.main()
    upload.assert_not_called()


def test_valid_model_cache_skips_all_preparation():
    with (
        patch.object(module, "verify_file", return_value=True),
        patch.object(module, "export_model") as build,
        patch.object(module, "download_file") as download,
        patch.object(module.subprocess, "run") as run,
    ):
        for model in module.DOWNLOADABLE_MODELS.values():
            module.prepare_model(model)
    build.assert_not_called()
    download.assert_not_called()
    run.assert_not_called()


@pytest.mark.parametrize("valid", [True, False])
def test_isolated_export_validates_all_outputs_before_replacing(tmp_path, valid):
    digest = module.hashlib.sha256(b"new").hexdigest()
    model = replace(module.DOWNLOADABLE_MODELS["HAT_GAN_X4_SHARPER"],
                    files=(("a.onnx", 3, digest), ("b.onnx", 3, digest)))
    folder = tmp_path / model.directory_name
    folder.mkdir()
    (folder / "b.onnx").write_bytes(b"old")

    def export(command, **kwargs):
        destination = Path(command[-1])
        (destination / "a.onnx").write_bytes(b"new")
        (destination / "b.onnx").write_bytes(b"new" if valid else b"bad")

    with patch.object(module, "MODELS_DIR", tmp_path), patch.object(module.subprocess, "run", side_effect=export) as run:
        if valid:
            module.prepare_model(model)
            assert all((folder / name).read_bytes() == b"new" for name, _, _ in model.files)
        else:
            with pytest.raises(RuntimeError, match="SHA-256"):
                module.prepare_model(model)
            assert not (folder / "a.onnx").exists()
            assert (folder / "b.onnx").read_bytes() == b"old"
        run.assert_called_once()
        assert not list(tmp_path.glob(".hat-gan-x4-sharper-*"))


def test_local_export_failure_cleans_temporary_output(tmp_path):
    model = module.REALESRGAN_GENERAL_WDN_X4V3

    def export(source, destination):
        destination.write_bytes(b"partial")
        raise RuntimeError("export failed")

    with (
        patch.object(module, "MODELS_DIR", tmp_path),
        patch.object(module, "MODEL_CACHE_DIR", tmp_path),
        patch.object(module, "download_file") as download,
        patch("tools.models.realesrgan_export.export_realesrgan_wdn_x4", side_effect=export),
    ):
        with pytest.raises(RuntimeError, match="export failed"):
            module.prepare_model(model)
        download.assert_called_once_with(
            module.WDN_SOURCE, tmp_path / "realesr-general-wdn-x4v3.pth", module.WDN_SIZE, module.WDN_SHA256,
        )
        assert not list(tmp_path.iterdir())


def test_catalog_sources():
    for model in module.DOWNLOADABLE_MODELS.values():
        assert sum((
            bool(model.huggingface_repository),
            model.key == module.BEN3.key,
            model.key in module.ISOLATED_EXPORTERS,
            model.key == module.REALESRGAN_GENERAL_WDN_X4V3.key,
        )) == 1
    assert module.WDN_SOURCE.startswith("https://github.com/")
    assert len(module.WDN_SHA256) == 64


def test_ben3_prepares_official_graph_and_license(tmp_path):
    with patch.object(module, "MODELS_DIR", tmp_path), patch.object(module, "download_file") as download:
        module.prepare_model(module.BEN3)
    folder = tmp_path / "ben3"
    files = {name: (size, digest) for name, size, digest in module.BEN3.files}
    assert module.verify_file(folder / "LICENSE.txt", *files["LICENSE.txt"])
    download.assert_called_once_with(module.BEN3_SOURCE, folder / "ben3.onnx", *files["ben3.onnx"])


def test_ben3_rejects_changed_license_before_caching(tmp_path):
    with (
        patch.object(module, "MODELS_DIR", tmp_path),
        patch.object(Path, "read_text", return_value="incomplete"),
        patch.object(module, "download_file") as download,
        pytest.raises(RuntimeError, match="Size mismatch"),
    ):
        module.prepare_model(module.BEN3)
    download.assert_not_called()
    assert not list((tmp_path / "ben3").iterdir())


def test_prepare_downloads_missing_files_from_upstream_and_preserves_cached_files(tmp_path):
    digest = module.hashlib.sha256(b"new").hexdigest()
    model = replace(module.DOWNLOADABLE_MODELS["MOGE2_VITS_NORMAL"],
                    files=(("a.onnx", 3, digest), ("onnx/b.onnx", 3, digest)))
    folder = tmp_path / model.directory_name
    folder.mkdir()
    (folder / "a.onnx").write_bytes(b"new")
    with (
        patch.object(module, "MODELS_DIR", tmp_path),
        patch.object(module, "PROJECT_ROOT", tmp_path),
        patch.object(module, "urlopen", return_value=io.BytesIO(b"new")) as download,
    ):
        module.prepare_model(model)
    download.assert_called_once()
    assert download.call_args.args[0].full_url == "https://huggingface.co/Ruicheng/moge-2-vits-normal-onnx/resolve/main/onnx/b.onnx"
    assert (folder / "onnx/b.onnx").read_bytes() == b"new"


def test_upload_copies_declared_files_without_remote_deletion():
    with (
        patch.object(module.shutil, "which", return_value="rclone"),
        patch.object(module.subprocess, "run") as run,
    ):
        module.upload_models()
    assert [call.args[0] for call in run.call_args_list] == [
        ["rclone", "copyto", str(module.MODELS_DIR / model.directory_name / name),
         f"{module.R2_REMOTE}/{model.directory_name}/{name}", "--progress"]
        for model in module.DOWNLOADABLE_MODELS.values() for name, _, _ in model.files
    ]


def test_verify_file_checks_size_and_sha256(tmp_path):
    path = tmp_path / "test.onnx"
    path.write_bytes(b"model")
    digest = module.hashlib.sha256(b"model").hexdigest()
    assert module.verify_file(path, 5, digest)
    with pytest.raises(RuntimeError, match="unexpected size"):
        module.verify_file(path, 4, digest)
    with pytest.raises(RuntimeError, match="unexpected SHA-256"):
        module.verify_file(path, 5, "invalid")
