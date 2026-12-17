from pathlib import Path

import bpy
from blendjob import JobRuntime

from .preferences import server_location
from .server import model_catalog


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


def request_required_models(runtime):
    result = yield from runtime.call("download_required_models", {"online": bpy.app.online_access})
    return result.value["downloaded"]


def prepare_models(runtime):
    runtime.submit(request_required_models(runtime))


runtime = JobRuntime(
    "anyimage",
    root=server_location,
    environment=ENVIRONMENT,
    post_setup=prepare_models,
)


JobOperator = runtime.JobOperator


def require_environment():
    if not runtime.is_ready():
        raise RuntimeError("Install the Any Image Environment first")


def model_files_installed(root, model):
    directory = Path(root) / "models" / model.directory_name
    try:
        return all((directory / name).stat().st_size == size for name, size, _checksum in model.files)
    except OSError:
        return False


def model_available(model_key):
    """Check just the requested model, independent of the default installation."""
    model = model_catalog.get_downloadable_model(model_key)
    errors = runtime.resource("model_manager").get("validation_errors", {})
    return not errors.get(model_key) and model_files_installed(runtime.root(), model)


def ai_status():
    """Return environment readiness, installed models and validation errors."""
    environment_ready = runtime.is_ready()
    errors = runtime.resource("model_manager").get("validation_errors", {})
    root = runtime.root()
    models = {
        key: {"key": key, "installed": model_files_installed(root, model), "validation_error": errors.get(key, "")}
        for key, model in model_catalog.DOWNLOADABLE_MODELS.items()
    }
    missing = tuple(
        key for key in model_catalog.DEFAULT_MODEL_KEYS
        if key not in models or not models[key]["installed"] or models[key]["validation_error"]
    )
    return {"environment_ready": environment_ready, "models": models, "missing_models": missing,
            "ready": environment_ready and not missing}
