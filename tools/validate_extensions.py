"""Validate release archives with Blender's bundled extension validator."""

import argparse
import subprocess
import sys
import tomllib
from pathlib import Path
from zipfile import ZipFile

from tools import project_config
from tools.editions import EDITIONS, edition_sources
from tools.pack import DIST_DIR, PLATFORMS, SOURCE_DIR, archive_filename, require_node_asset


def validate_archives(paths):
    import bpy

    require_node_asset()
    version = project_config()["project"]["version"]
    source_manifest = tomllib.loads((SOURCE_DIR / "blender_manifest.toml").read_text(encoding="utf-8"))
    name = source_manifest["name"].replace(" ", "")
    validator = Path(bpy.utils.system_resource("SCRIPTS")) / "addons_core/bl_pkg/cli/blender_ext.py"
    for path in paths:
        with ZipFile(path) as archive:
            manifest = tomllib.loads(archive.read("blender_manifest.toml").decode())
            edition = "lite" if path.name.startswith(f"{name}_Lite.v") else "full"
            (platform,) = manifest["platforms"]
            if (
                manifest["id"] != source_manifest["id"]
                or manifest["name"] != source_manifest["name"]
                or manifest["version"] != version
                or platform not in PLATFORMS
            ):
                raise ValueError(f"Unexpected manifest: {path}")
            if path.name != archive_filename(name, version, platform, edition):
                raise ValueError(f"Unexpected archive name: {path}")
            if manifest.get("wheels") != source_manifest["wheels"]:
                raise ValueError(f"Unexpected wheels: {path}")
            sources = edition_sources(SOURCE_DIR, edition)
            expected = (
                {p.as_posix() for p in sources}
                | {"blender_manifest.toml"}
                | {p.removeprefix("./") for p in manifest["wheels"]}
            )
            if set(archive.namelist()) != expected:
                raise ValueError(f"Unexpected archive contents: {path}")
            for relative, source in sources.items():
                if archive.read(relative.as_posix()) != source.read_bytes():
                    raise ValueError(f"Stale source in archive: {path}: {relative}")
            if edition == "lite":
                if "network" in manifest.get("permissions", {}) or any(
                    Path(wheel).name.lower().startswith(("onnx", "torch-"))
                    for wheel in manifest["wheels"]
                ):
                    raise ValueError(f"AI dependency or permission in Lite: {path}")
        subprocess.run([sys.executable, str(validator), "validate", str(path)], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", nargs="*", type=Path)
    args = parser.parse_args()
    if not args.archives:
        version = project_config()["project"]["version"]
        name = tomllib.loads((SOURCE_DIR / "blender_manifest.toml").read_text(encoding="utf-8"))["name"]
        args.archives = [
            DIST_DIR / archive_filename(name, version, platform, edition)
            for platform in PLATFORMS for edition in EDITIONS
        ]
    validate_archives(args.archives)


if __name__ == "__main__":
    main()
