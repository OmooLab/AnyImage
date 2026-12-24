"""Select the extension sources for each edition."""

from pathlib import Path

EDITIONS = ("full", "lite")
LITE_SOURCES = {
    Path("__init__.py"): Path("__init__.lite.py"),
    Path("api.py"): Path("api.lite.py"),
    Path("runtime.py"): Path("runtime.lite.py"),
}
AI_PATHS = (
    "ai_ui.py",
    "ai_preferences.py",
    "ai_translations.py",
    "common/ai.py",
    "common/image_input.py",
    "features/ai_setup.py",
    "features/cutout/ai_operators.py",
    "features/cutout/tripo.py",
    "features/remove_bg.py",
    "features/to_depth_plane.py",
    "features/to_panorama.py",
    "features/upscale.py",
    "server",
)


def edition_sources(source, edition):
    """Map archive paths to source files for the selected edition."""
    if edition not in EDITIONS:
        raise ValueError(f"Unsupported edition: {edition}")
    for required in LITE_SOURCES:
        if not (source / required).is_file():
            raise RuntimeError(f"Missing edition source: {source / required}")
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
        if relative in LITE_SOURCES.values():
            continue
        if edition == "lite":
            if relative in ai_paths or any(parent in ai_paths for parent in relative.parents):
                continue
            if relative in LITE_SOURCES:
                path = source / LITE_SOURCES[relative]
        files[relative] = path
    files[Path("LICENSE")] = source.parents[1] / "LICENSE"
    for path in files.values():
        if not path.is_file():
            raise RuntimeError(f"Missing edition source: {path}")
    return files
