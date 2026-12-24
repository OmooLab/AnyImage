from pathlib import Path
import sys

import bpy
from blendjob import JobRuntime

from .preferences import configured_use_mirror, server_location
from .server import model_catalog


ONLINE_ACCESS_HINT = 'Enable "Allow Online Access" in Edit > Preferences > System.'

ENVIRONMENT = {
    "python": "3.12",
    "packages": [
        "numpy==2.4.2",
        "scipy==1.17.1",
        "pillow==12.1.1",
    ],
    "platform_packages": {
        "windows": ["onnxruntime-directml==1.24.4"],
        "default": ["onnxruntime==1.24.4"],
    },
}

# Approximate uncached download for uv, Python 3.12 and the wheels above.
ENVIRONMENT_DOWNLOAD_MB = {"win32": 130, "darwin": 100, "linux": 140}[sys.platform]


def prepare_models(runtime):
    missing = missing_default_models(runtime.root())
    if not missing:
        return

    def download_defaults():
        for key in missing:
            yield from download_model_job(key)

    runtime.submit(download_defaults())


runtime = JobRuntime(
    "anyimage",
    root=server_location,
    environment=ENVIRONMENT,
    post_setup=prepare_models,
)


JobOperator = runtime.JobOperator


def require_online_access():
    if not bpy.app.online_access:
        raise RuntimeError(ONLINE_ACCESS_HINT)


def require_environment():
    if not runtime.is_ready():
        raise RuntimeError("Install the Any Image Environment first")


def model_files_installed(root, model):
    directory = Path(root) / "models" / model.directory_name
    try:
        return all((directory / name).stat().st_size == size for name, size, _checksum in model.files)
    except OSError:
        return False


def model_available(model_key, root=None):
    """Only apply the active server's validation errors to its own directory."""
    model = model_catalog.get_downloadable_model(model_key)
    current = runtime.root()
    if root is not None and root != current:
        return model_files_installed(root, model)
    errors = runtime.resource("model_manager").get("validation_errors", {})
    return not errors.get(model_key) and model_files_installed(current, model)


def missing_default_models(root):
    return tuple(key for key in model_catalog.DEFAULT_MODEL_KEYS if not model_available(key, root))


def download_model_job(model):
    require_online_access()
    require_environment()
    model_catalog.get_downloadable_model(model)
    yield from runtime.call("download_model", {"model": model, "use_mirror": configured_use_mirror()})
    return model


def model_status():
    """Return installation and validation status for each downloadable model."""
    errors = runtime.resource("model_manager").get("validation_errors", {})
    root = runtime.root()
    return {
        key: {"key": key, "installed": model_files_installed(root, model), "validation_error": errors.get(key, "")}
        for key, model in model_catalog.DOWNLOADABLE_MODELS.items()
    }


def ai_status():
    """Return environment readiness, installed models and validation errors."""
    return {"environment_ready": runtime.is_ready(), "models": model_status()}
