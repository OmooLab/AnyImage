from pathlib import Path


class FakeModels:
    def get_session(self, model_key, device):
        return object()


class FakeJobContext:
    def __init__(self, directory, function, models=None):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.function = function
        self.models = models or FakeModels()
        self.status = {}
        self.logs = []

    def resource(self, name):
        if name != "model_manager":
            raise KeyError(name)
        return self.models

    def progress(self, progress, message, **message_args):
        self.status = {
            "progress": progress,
            "message": message,
            "message_args": message_args,
        }

    def log(self, message, *, level="INFO"):
        self.logs.append((level, message))

    def check_cancelled(self):
        return None
