import gc
import hashlib
import time
from pathlib import Path

from . import model_catalog
from .model_download import download_model
from .models import model_adapter
from .models.onnx_runtime import OnnxResourceError


class ModelManager:
    """Own downloaded model files and loaded inference sessions."""

    def __init__(self, models_directory):
        self.models_directory = Path(models_directory)
        self.sessions = {}
        self.verified_files = {}
        self.validation_errors = {}

    def directory(self, model_key):
        model = model_catalog.get_downloadable_model(model_key)
        return self.models_directory / model.directory_name

    def ready(self, model_key):
        model = model_catalog.get_downloadable_model(model_key)
        directory = self.directory(model_key)
        for filename, size, checksum in model.files:
            path = directory / filename
            try:
                stat = path.stat()
                if stat.st_size != size:
                    return False
                identity = (stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
                cached = self.verified_files.get(path)
                # Windows can coalesce timestamps for immediately repeated writes.
                cacheable = (
                    size >= 1024 * 1024
                    and time.time_ns() - stat.st_mtime_ns > 1_000_000_000
                )
                if not cacheable or cached != (identity, checksum):
                    with path.open("rb") as stream:
                        actual = hashlib.file_digest(stream, "sha256").hexdigest()
                    if actual != checksum:
                        return False
                    if cacheable:
                        self.verified_files[path] = (identity, checksum)
            except OSError:
                return False
        return True

    def get_session(self, model_key, device):
        model = model_catalog.get_downloadable_model(model_key)
        if not self.ready(model_key):
            message = f"{model.label} files failed validation; download the model again"
            self.validation_errors[model_key] = message
            self._release_model(model)
            raise RuntimeError(message)
        self.validation_errors.pop(model_key, None)
        device = model.device or device
        cached = self.sessions.get(model.family)
        if cached and cached[:2] == (model_key, device):
            return cached[2]
        del cached
        if self.sessions.pop(model.family, None) is not None:
            gc.collect()

        adapter = model_adapter(model_key)
        directory = self.directory(model_key)
        for attempt in range(2):
            try:
                session = adapter.create_session(directory, device)
                break
            except (OnnxResourceError, MemoryError):
                if attempt:
                    raise
            # Leave the exception scope before collecting failed session frames.
            self.clear()
        self.sessions[model.family] = (model_key, device, session)
        return session

    def _release_model(self, model):
        if model.family in self.sessions and self.sessions[model.family][0] == model.key:
            del self.sessions[model.family]
            gc.collect()

    def snapshot(self):
        loaded = {"background": None, "geometry": None, "upscale": None}
        for family, (key, _, _) in self.sessions.copy().items():
            loaded["geometry" if family == "moge" else family] = key
        return {"loaded": loaded, "validation_errors": dict(self.validation_errors)}

    def clear(self):
        """Unload idle sessions without discarding model validation results."""
        self.sessions.clear()
        gc.collect()

    def close(self):
        self.clear()
        self.verified_files.clear()
        self.validation_errors.clear()

    def download_missing(self, context, model_keys, *, online=True):
        missing = []
        for key in model_keys:
            if self.ready(key):
                self.validation_errors.pop(key, None)
            else:
                missing.append(key)
        if not missing:
            context.progress(1.0, "Required models are ready")
            return {"downloaded": []}

        if not online:
            raise RuntimeError("Online Access is disabled in Blender Preferences")

        total = len(missing)
        for index, model_key in enumerate(missing):

            def report(value, message, *, offset=index, **message_args):
                context.progress((offset + value) / total, message, **message_args)

            self.download(context, model_key, report)
        return {"downloaded": missing}

    def download(self, context, model_key, progress=None):
        model = model_catalog.get_downloadable_model(model_key)
        context.check_cancelled()
        self._release_model(model)
        directory = self.directory(model_key)
        for filename, _size, _checksum in model.files:
            self.verified_files.pop(directory / filename, None)
        download_model(model, directory, progress or context.progress, context.check_cancelled)
        context.check_cancelled()
        self.validation_errors.pop(model_key, None)
