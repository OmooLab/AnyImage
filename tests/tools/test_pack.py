import subprocess
import tomllib
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import pytest

from tools import pack


def test_ai_dependencies_are_locked_and_separate_from_extension_wheels():
    ai = pack.project_config()["dependency-groups"]["ai"]
    with (pack.PROJECT_ROOT / "uv.lock").open("rb") as file:
        packages = {item["name"]: item for item in tomllib.load(file)["package"]}
    locked = packages["anyimage"]["dev-dependencies"]["ai"]
    assert {f"{item['name']}=={packages[item['name']]['version']}" for item in locked} == set(ai)
    with (pack.SOURCE_DIR / "blender_manifest.toml").open("rb") as file:
        wheels = tomllib.load(file)["wheels"]
    bundled = {Path(wheel).name.split("-", 1)[0].replace("_", "-") for wheel in wheels}
    assert bundled.isdisjoint(item["name"] for item in locked)


@pytest.fixture
def source(tmp_path, monkeypatch):
    """Build real ZIPs with small stand-ins for the asset and wheels."""
    root = tmp_path / "src" / "anyimage"
    (root / "assets").mkdir(parents=True)
    (root / "assets/O_AnyImage.blend").write_bytes(b"asset")
    (root / "assets/O_AnyImage.blend1").touch()
    (root / "__init__.py").touch()
    (root / "__init_lite__.py").touch()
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


def test_platform_archives_and_permissions(source, tmp_path, monkeypatch):
    wheel = tmp_path / "blendjob-0.1.32-py3-none-any.whl"
    wheel.write_bytes(b"wheel")
    monkeypatch.setattr(pack, "download_wheels", lambda platform, dest, edition: [wheel] if edition == "full" else [])
    paths = pack.build_all()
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
        assert (f"wheels/{wheel.name}" in names) == full
        assert manifest["tagline"] == "It makes images a starting point for creating in Blender"
        assert manifest["platforms"] == [path.stem.split(".")[-1]]
        permissions = manifest["permissions"]
        assert permissions["clipboard"] == "Paste images from the system clipboard"
        assert permissions["files"] == "Read source and clipboard images, and save image edits"
        assert ("network" in permissions) == full


def test_manifest_and_archive_exclude_blender_numpy(source, tmp_path):
    wheels = [
        tmp_path / "blendjob-0.1.32-py3-none-any.whl",
        tmp_path / "scipy-1.17.1-cp311-cp311-win_amd64.whl",
        tmp_path / "numpy-1.26.4-cp311-cp311-win_amd64.whl",
    ]
    for wheel in wheels:
        wheel.touch()
    manifest = tomllib.loads(pack.manifest_for_platform("windows-x64", wheels))
    assert manifest["wheels"] == [f"./wheels/{wheel.name}" for wheel in wheels[:2]]
    with ZipFile(pack._build_extension("windows-x64", wheels[-1:])) as archive:
        assert not any("numpy-" in name for name in archive.namelist())
        assert tomllib.loads(archive.read("blender_manifest.toml").decode())["wheels"] == []


@pytest.mark.parametrize("platform,pip_platform", pack.PIP_PLATFORMS.items())
def test_downloads_both_python_versions_for_each_platform(source, tmp_path, platform, pip_platform):
    def fake_run(command, check):
        assert check
        target = Path(command[command.index("--dest") + 1])
        tag = "cp" + target.name.replace(".", "")
        if target.name == "3.13":
            constraints = Path(command[command.index("--constraint") + 1])
            assert constraints.read_text() == "blendjob==0.1.32"
        else:
            assert "--constraint" not in command
        for name in (
            "blendjob-0.1.32-py3-none-any.whl",
            f"scipy-1.17.1-{tag}-{tag}-{pip_platform}.whl",
            f"numpy-2.1.0-{tag}-{tag}-{pip_platform}.whl",
        ):
            (target / name).write_bytes(b"wheel")

    with patch.object(pack.subprocess, "run", side_effect=fake_run) as run:
        wheels = pack.download_wheels(platform, tmp_path)
    assert run.call_count == 2
    targets = [("3.11", "numpy>=1.26,<2.0"), ("3.13", "numpy>=2.1,<3.0")]
    for call, (version, numpy_requirement) in zip(run.call_args_list, targets):
        command = call.args[0]
        assert "blendjob==0.1.32" in command
        assert str(source / "wheels") not in command
        assert f"--python-version={version}" in command and "--implementation=cp" in command
        assert f"--platform={pip_platform}" in command
        assert [value for value in command if value.startswith("numpy")] == [numpy_requirement]
    assert len(wheels) == 3
    assert [wheel.name for wheel in wheels] == sorted({wheel.name for wheel in wheels})
    assert not any(wheel.name.startswith("numpy-") for wheel in wheels)
    with ZipFile(pack._build_extension(platform, wheels)) as archive:
        manifest = tomllib.loads(archive.read("blender_manifest.toml").decode())
        expected = {f"wheels/{wheel.name}" for wheel in wheels}
        assert {name[2:] for name in manifest["wheels"]} == expected
        assert {name for name in archive.namelist() if name.startswith("wheels/")} == expected


def test_rejects_unknown_platform():
    with pytest.raises(ValueError, match="Unsupported platform"):
        pack.build_extension("windows-arm64")


def test_local_wheels_remove_stale_versions(source, tmp_path):
    dest = source / "wheels"
    dest.mkdir()
    (dest / "numpy-1.26.4-cp311-cp311-win_amd64.whl").touch()
    (dest / "scipy-1.14.0-cp311-cp311-win_amd64.whl").touch()
    (dest / "notes.txt").write_text("keep")
    wheel = tmp_path / "scipy-1.17.1-cp311-cp311-win_amd64.whl"
    wheel.write_bytes(b"new")
    with patch.object(pack, "download_wheels", return_value=[wheel]):
        result = pack.prepare_local_dependencies("windows-x64")
    assert result == [dest / wheel.name]
    assert result[0].read_bytes() == b"new"
    assert (dest / "notes.txt").exists()
    manifest = tomllib.loads((source / "blender_manifest.toml").read_text())
    assert manifest["wheels"] == [f"./wheels/{wheel.name}"]
    assert manifest["platforms"] == ["windows-x64"]
    assert "permissions" in manifest


@pytest.mark.parametrize("error", ["download failed", "Python 3.13"])
def test_failed_or_empty_second_download_keeps_local_files(source, error):
    manifest = source / "blender_manifest.toml"
    manifest.write_bytes(b"original manifest")
    old = source / "wheels/old.whl"
    old.parent.mkdir()
    old.write_bytes(b"original wheel")

    def fake_run(command, check):
        target = Path(command[command.index("--dest") + 1])
        if target.name == "3.11":
            (target / "blendjob-0.1.32-py3-none-any.whl").write_bytes(b"wheel")
        elif error == "download failed":
            raise RuntimeError(error)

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
        patch.object(pack, "build_extension") as build_extension,
    ):
        pack.main(args)
    assets.assert_called_once_with(["uv", "run", "--group", "blender", "build-assets"], cwd=pack.PROJECT_ROOT, check=True)
    build.assert_called_once_with(pack.EDITIONS, platforms)
    build_extension.assert_not_called()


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
