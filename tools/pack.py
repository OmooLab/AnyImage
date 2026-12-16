import argparse
import platform as host_platform
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from tools import PROJECT_ROOT, project_config
from tools.editions import EDITIONS, edition_sources


SOURCE_DIR = PROJECT_ROOT / "src" / "anyimage"
DIST_DIR = PROJECT_ROOT / "dist"
PYTHON_TARGETS = ("3.11", "3.13")
PIP_PLATFORMS = {
    "windows-x64": "win_amd64",
    "macos-arm64": "macosx_12_0_arm64",
    "linux-x64": "manylinux2014_x86_64",
}
PLATFORMS = tuple(PIP_PLATFORMS)


def require_node_asset():
    """Fail before packaging when the generated node asset is absent."""
    asset_path = SOURCE_DIR / "assets" / "O_AnyImage.blend"
    if not asset_path.is_file():
        raise RuntimeError(
            "Node asset is missing; run: uv run --group blender build-assets"
        )


def dependency_name(requirement):
    return re.split(r"[\s\[<>=!~;@]", requirement, maxsplit=1)[0].lower().replace("_", "-")


def extension_requirements():
    """Bundle only direct requirements. Blender supplies NumPy."""
    dependencies = project_config()["project"]["dependencies"]
    requirements = {dependency_name(item): item for item in dependencies}
    requirements.pop("numpy", None)
    return requirements


def download_wheels(platform, destination):
    """Download the pinned extension wheels for one target platform."""
    dependencies = extension_requirements()
    if not dependencies:
        return []
    wheels_by_name = {}
    for python_version in PYTHON_TARGETS:
        target_directory = destination / python_version
        target_directory.mkdir()
        # materialyoucolor declares Pillow, but its quantizer and scorer work without it.
        command = [
            sys.executable, "-m", "pip", "download", *dependencies.values(), "--no-deps",
            "--dest", str(target_directory), "--only-binary=:all:",
            f"--python-version={python_version}",
            "--implementation=cp",
            f"--platform={PIP_PLATFORMS[platform]}",
        ]
        if platform == "linux-x64":
            command.extend([
                "--platform=manylinux_2_27_x86_64",
                "--platform=manylinux_2_28_x86_64",
            ])
        subprocess.run(command, check=True)
        wheels = {
            dependency_name(wheel.name.split("-", 1)[0]): wheel
            for wheel in target_directory.glob("*.whl")
        }
        missing = dependencies.keys() - wheels.keys()
        if missing:
            raise RuntimeError(f"Missing wheels for {platform}, Python {python_version}: {sorted(missing)}")
        for name in dependencies:
            wheel = wheels[name]
            wheels_by_name[wheel.name] = wheel
    return [wheels_by_name[name] for name in sorted(wheels_by_name)]


def current_platform():
    target = {
        ("Windows", "amd64"): "windows-x64",
        ("Darwin", "arm64"): "macos-arm64",
        ("Linux", "x86_64"): "linux-x64",
    }.get((host_platform.system(), host_platform.machine().lower()))
    if target is None:
        raise ValueError("Unsupported host platform; specify --platform explicitly")
    return target


def prepare_local_dependencies(platform):
    """Synchronize local wheels and Manifest after a successful download."""
    if platform not in PLATFORMS:
        raise ValueError(f"Unsupported platform: {platform}")
    with tempfile.TemporaryDirectory() as directory:
        wheels = download_wheels(platform, Path(directory))
        manifest = manifest_for_platform(platform, wheels)
        destination = SOURCE_DIR / "wheels"
        destination.mkdir(exist_ok=True)
        for wheel in wheels:
            shutil.copy2(wheel, destination / wheel.name)
        selected = {wheel.name for wheel in wheels}
        for wheel in destination.glob("*.whl"):
            if wheel.name not in selected:
                wheel.unlink()
        manifest_path = SOURCE_DIR / "blender_manifest.toml"
        temporary_manifest = manifest_path.with_suffix(".toml.tmp")
        temporary_manifest.write_text(manifest, encoding="utf-8")
        temporary_manifest.replace(manifest_path)
    return sorted(destination.glob("*.whl"))


def manifest_for_platform(platform, wheels, edition="full"):
    """Return manifest text for one platform and its downloaded wheels."""
    text = (SOURCE_DIR / "blender_manifest.toml").read_text(encoding="utf-8")
    version = project_config()["project"]["version"]
    text = re.sub(r'^version = .*$', f'version = "{version}"', text, flags=re.MULTILINE)
    if edition == "lite":
        text = re.sub(r'^network = .*\n', '', text, flags=re.MULTILINE)
    head, separator, tables = text.partition("\n[")
    lines = [line for line in head.split("\n") if not line.strip().startswith(("platforms =", "wheels ="))]
    index = next((i + 1 for i, line in enumerate(lines) if line.strip().startswith("blender_version_min")), len(lines))
    wheel_names = ", ".join(f'"./wheels/{wheel.name}"' for wheel in wheels)
    lines[index:index] = [f'platforms = ["{platform}"]', f"wheels = [{wheel_names}]"]
    return ("\n".join(lines) + separator + tables).rstrip("\n") + "\n"


def archive_filename(name, version, platform, edition):
    suffix = "_Lite" if edition == "lite" else ""
    return f"{name.replace(' ', '')}{suffix}.v{version}.{platform}.zip"


def _build_extension(platform, wheels, edition="full"):
    require_node_asset()
    manifest_text = manifest_for_platform(platform, wheels, edition)
    manifest = tomllib.loads(manifest_text)
    output_path = DIST_DIR / archive_filename(manifest["name"], manifest["version"], platform, edition)
    DIST_DIR.mkdir(exist_ok=True)
    with ZipFile(output_path, "w", ZIP_DEFLATED) as archive:
        for relative_path, source_path in sorted(edition_sources(SOURCE_DIR, edition).items()):
            archive.write(source_path, relative_path)
        archive.writestr("blender_manifest.toml", manifest_text)
        for wheel in wheels:
            archive.write(wheel, Path("wheels") / wheel.name)
    return output_path


def build_all(editions=EDITIONS, platforms=PLATFORMS):
    archives = []
    for platform in platforms:
        if platform not in PLATFORMS:
            raise ValueError(f"Unsupported platform: {platform}")
        with tempfile.TemporaryDirectory() as directory:
            wheels = download_wheels(platform, Path(directory))
            archives.extend(_build_extension(platform, wheels, edition) for edition in editions)
    return archives


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Pack Blender extensions or prepare local dependencies"
    )
    parser.add_argument(
        "-l",
        "--local",
        action="store_true",
        help="Update source wheels and Manifest for local testing",
    )
    parser.add_argument(
        "-p",
        "--platform",
        choices=PLATFORMS,
        help="Build one platform; --local defaults to this computer",
    )
    parser.add_argument("--edition", choices=EDITIONS, help="Build only one edition; defaults to both")
    args = parser.parse_args(argv)
    if args.local and args.edition == "lite":
        parser.error("--local supports full only; install the assembled Lite archive for testing")
    if args.local:
        platform = args.platform or current_platform()
        wheels = prepare_local_dependencies(platform)
        print(
            f"Prepared {len(wheels)} wheels for {platform} in {SOURCE_DIR / 'wheels'}"
        )
        print(f"Updated {SOURCE_DIR / 'blender_manifest.toml'}")
        return
    subprocess.run(
        ["uv", "run", "--group", "blender", "build-assets"],
        cwd=PROJECT_ROOT, check=True,
    )
    extension_paths = build_all(
        (args.edition,) if args.edition else EDITIONS,
        (args.platform,) if args.platform else PLATFORMS,
    )
    for extension_path in extension_paths:
        size_mib = extension_path.stat().st_size / (1024 * 1024)
        print(f"Built {extension_path} ({size_mib:.2f} MiB)")


if __name__ == "__main__":
    main()
