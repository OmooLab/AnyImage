"""Select shared source files and the root edition entry point."""

from pathlib import Path

EDITIONS = ("full", "lite")
AI_PATHS = (
    "ai_ui.py",
    "ai_preferences.py",
    "ai_translations.py",
    "common/ai.py",
    "common/image_input.py",
    "operators/ai_setup.py",
    "operators/convert_to_panorama.py",
    "operators/depth_plane.py",
    "operators/cutout_tool/ai_operators.py",
    "operators/remove_background.py",
    "operators/upscale.py",
    "runtime.py",
    "server",
)


def edition_sources(source, edition):
    """Map archive paths to shared source files and the root entry point."""
    if edition not in EDITIONS:
        raise ValueError(f"Unsupported edition: {edition}")
    if not (source / "__init__.py").is_file():
        raise RuntimeError(f"Missing edition source: {source / '__init__.py'}")
    files = {}
    ai_paths = set(map(Path, AI_PATHS))
    for path in source.rglob("*"):
        relative = path.relative_to(source)
        if not path.is_file() or any(
            part.startswith(".") or part == "__pycache__" for part in relative.parts
        ):
            continue
        if relative.parts[0] == "wheels" or path.name == "blender_manifest.toml":
            continue
        if path.suffix.startswith(".blend") and path.suffix != ".blend":
            continue
        if edition == "lite":
            if relative == Path("__init_lite__.py"):
                continue
            if relative in ai_paths or any(parent in ai_paths for parent in relative.parents):
                continue
            if relative == Path("__init__.py"):
                path = source / "__init_lite__.py"
        files[relative] = path
    files[Path("LICENSE")] = source.parents[1] / "LICENSE"
    for path in files.values():
        if not path.is_file():
            raise RuntimeError(f"Missing edition source: {path}")
    return files
