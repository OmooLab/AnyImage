"""Expose project packages and isolate Blender from the user's installation."""
from importlib.util import find_spec
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from tests.support.paths import PROJECT_ROOT

sys.path[:0] = [str(PROJECT_ROOT / "src"), str(PROJECT_ROOT / "src/anyimage")]


def pytest_configure(config):
    """Select an empty user directory before test collection imports bpy."""
    directory = TemporaryDirectory(prefix="anyimage-blender-")
    os.environ["BLENDER_USER_RESOURCES"] = directory.name
    config.add_cleanup(directory.cleanup)

    # The bpy wheel keeps Blender's bundled PyOpenColorIO outside the host Python path.
    bpy = find_spec("bpy")
    if bpy and bpy.origin:
        for module in Path(bpy.origin).parent.glob("*/python/lib/**/site-packages/PyOpenColorIO"):
            sys.path.insert(0, str(module.parent))
