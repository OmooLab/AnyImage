import subprocess
import tomllib
from importlib import metadata
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import pytest

from tools import pack


def test_locked_dependencies_and_manifest():
    config = pack.project_config()
    ai = config["dependency-groups"]["ai"]
    with (pack.PROJECT_ROOT / "uv.lock").open("rb") as file:
        packages = {item["name"]: item for item in tomllib.load(file)["package"]}
    locked = packages["anyimage"]["dev-dependencies"]["ai"]
    assert {f"{item['name']}=={packages[item['name']]['version']}" for item in locked} == set(ai)
    with (pack.SOURCE_DIR / "blender_manifest.toml").open("rb") as file:
        wheels = tomllib.load(file)["wheels"]
    assert {item["name"] for item in packages["anyimage"]["dependencies"]} == {"blendjob", "numpy"}
    version = packages["blendjob"]["version"]
    assert f"blendjob=={version}" in config["project"]["dependencies"]
    assert wheels == [f"./wheels/blendjob-{version}-py3-none-any.whl"]


@pytest.fixture
def wheel(tmp_path):
    path = tmp_path / f"blendjob-{metadata.version('blendjob')}-py3-none-any.whl"
    path.write_bytes(b"wheel")
    return path


@pytest.fixture
def source(tmp_path, monkeypatch):
    """Build real ZIPs with small stand-ins for the asset and wheels."""
    root = tmp_path / "src" / "anyimage"
    (root / "assets").mkdir(parents=True)
    (root / "assets/O_AnyImage.blend").write_bytes(b"asset")
    (root / "assets/O_AnyImage.blend1").touch()
    for name in ("__init__", "api", "runtime"):
        (root / f"{name}.py").touch()
        (root / f"{name}.lite.py").touch()
    (tmp_path / "LICENSE").touch()
    manifest = "blender_manifest.toml"
    (root / manifest).write_bytes((pack.SOURCE_DIR / manifest).read_bytes())
    monkeypatch.setattr(pack, "SOURCE_DIR", root)
    monkeypatch.setattr(pack, "DIST_DIR", tmp_path / "dist")
    return root


def test_asset_failure_stops_packaging():
    failure = subprocess.CalledProcessError(1, "build-assets")
    with (
        patch.object(pack.subprocess, "run", side_effect=failure),
        patch.object(pack, "build_all") as build,
        patch.object(pack, "download_wheels") as download,
        pytest.raises(subprocess.CalledProcessError),
    ):
        pack.main([])
    build.assert_not_called()
    download.assert_not_called()


def test_rejects_missing_generated_node_asset(tmp_path, monkeypatch):
    monkeypatch.setattr(pack, "SOURCE_DIR", tmp_path)
    with pytest.raises(RuntimeError, match="uv run --group blender build-assets"):
        pack._build_extension("windows-x64", [])


def test_platform_archives_and_permissions(source, wheel):
    with patch.object(pack, "download_wheels", return_value=[wheel]) as download:
        paths = pack.build_all()
    download.assert_called_once()
    version = tomllib.loads((source / "blender_manifest.toml").read_text())["version"]
    assert {path.name for path in paths} == {
        f"{name}.v{version}.{platform}.zip"
        for platform in pack.PLATFORMS for name in ("AnyImage", "AnyImage_Lite")
    }
    for path in paths:
        full = not path.name.startswith("AnyImage_Lite")
        with ZipFile(path) as archive:
            names = set(archive.namelist())
            manifest = tomllib.loads(archive.read("blender_manifest.toml").decode())
        assert "__init__.py" in names and "anyimage/__init__.py" not in names
        assert "assets/O_AnyImage.blend" in names and "assets/O_AnyImage.blend1" not in names
        assert manifest["wheels"] == [f"./wheels/{wheel.name}"]
        assert {name for name in names if name.startswith("wheels/")} == {f"wheels/{wheel.name}"}
        assert manifest["tagline"] == "It makes images a starting point for creating in Blender"
        assert manifest["platforms"] == [path.stem.split(".")[-1]]
        permissions = manifest["permissions"]
        assert permissions["clipboard"] == "Paste images from the system clipboard"
        assert permissions["files"] == "Read source and clipboard images, and save image edits"
        assert ("network" in permissions) == full


def test_downloads_only_universal_extension_dependencies(tmp_path, wheel, source):
    (source / "wheels").mkdir(exist_ok=True)
    (tmp_path / "numpy-2.1.0-cp311-cp311-win_amd64.whl").touch()
    with patch.object(pack.subprocess, "run") as run:
        assert pack.download_wheels(tmp_path) == [wheel]
    run.assert_called_once()
    command = run.call_args.args[0]
    assert "--find-links" not in command
    assert f"blendjob=={metadata.version('blendjob')}" in command
    assert "--no-deps" in command and "--platform=any" in command
    assert not any(value.startswith("numpy") for value in command)


def test_rejects_unknown_platform():
    with pytest.raises(ValueError, match="Unsupported platform"):
        pack.build_all(platforms=("windows-arm64",))


def test_local_wheels_remove_stale_versions(source, wheel):
    dest = source / "wheels"
    dest.mkdir()
    (dest / "old-cp311-cp311-win_amd64.whl").touch()
    (dest / "notes.txt").write_text("keep")
    with patch.object(pack, "download_wheels", return_value=[wheel]):
        result = pack.prepare_local_dependencies("windows-x64")
    assert result == [dest / wheel.name]
    assert result[0].read_bytes() == wheel.read_bytes()
    assert (dest / "notes.txt").exists()
    manifest = tomllib.loads((source / "blender_manifest.toml").read_text())
    assert manifest["wheels"] == [f"./wheels/{wheel.name}"]
    assert manifest["platforms"] == ["windows-x64"]
    assert "permissions" in manifest


@pytest.mark.parametrize("error", ["download failed", "Missing universal wheels.*blendjob"])
def test_failed_or_incompatible_download_keeps_local_files(source, error):
    manifest = source / "blender_manifest.toml"
    manifest.write_bytes(b"original manifest")
    old = source / "wheels/old.whl"
    old.parent.mkdir()
    old.write_bytes(b"original wheel")

    def fake_run(command, check):
        target = Path(command[command.index("--dest") + 1])
        if error == "download failed":
            raise RuntimeError(error)
        (target / f"blendjob-{metadata.version('blendjob')}-cp311-cp311-win_amd64.whl").touch()

    with patch.object(pack.subprocess, "run", side_effect=fake_run), pytest.raises(RuntimeError, match=error):
        pack.prepare_local_dependencies("windows-x64")
    assert manifest.read_bytes() == b"original manifest"
    assert old.read_bytes() == b"original wheel"


def test_local_flag_defaults_to_host_and_does_not_build():
    with (
        patch.object(pack, "current_platform", return_value="windows-x64"),
        patch.object(pack, "prepare_local_dependencies", return_value=[]) as prepare,
        patch.object(pack, "build_all") as build,
    ):
        pack.main(["-l"])
    prepare.assert_called_once_with("windows-x64")
    build.assert_not_called()


@pytest.mark.parametrize("args,platforms", [([], pack.PLATFORMS), (["-p", "linux-x64"], ("linux-x64",))])
def test_platform_selection_builds_assets_first(tmp_path, args, platforms):
    extension = tmp_path / "AnyImage.v1.0.1.linux-x64.zip"
    extension.touch()
    with (
        patch.object(pack.subprocess, "run") as assets,
        patch.object(pack, "build_all", return_value=[extension]) as build,
    ):
        pack.main(args)
    assets.assert_called_once_with(["uv", "run", "--group", "blender", "build-assets"], cwd=pack.PROJECT_ROOT, check=True)
    build.assert_called_once_with(pack.EDITIONS, platforms)


@pytest.mark.parametrize("system,machine,expected", [
    ("Windows", "AMD64", "windows-x64"),
    ("Darwin", "arm64", "macos-arm64"),
    ("Linux", "x86_64", "linux-x64"),
])
def test_detects_supported_hosts(system, machine, expected):
    with (
        patch.object(pack.host_platform, "system", return_value=system),
        patch.object(pack.host_platform, "machine", return_value=machine),
    ):
        assert pack.current_platform() == expected
