from pathlib import Path

import bpy

from ..preferences import ADDON_PACKAGE, server_location
from ..runtime import (
    JobOperator, ai_status, model_available, model_files_installed, request_required_models, require_environment, runtime,
)
from ..server.model_catalog import DEFAULT_MODEL_KEYS, get_downloadable_model


ONLINE_ACCESS_HINT = 'Enable "Allow Online Access" in Edit > Preferences > System.'


def check_online_access(context):
    if bpy.app.online_access:
        return True
    if context is None or bpy.app.background:
        raise RuntimeError(ONLINE_ACCESS_HINT)

    def draw(menu, _context):
        menu.layout.label(text=ONLINE_ACCESS_HINT, icon="ERROR")

    context.window_manager.popup_menu(draw)
    return False


def server_root(location):
    if not str(location).strip():
        raise ValueError("Choose a Server Location")
    selected = Path(location).expanduser().resolve()
    root = next(
        (path for path in (selected, *selected.parents) if path.name.lower() == ".anyimage"),
        selected / ".anyimage",
    )
    if root.resolve() != root:
        raise ValueError("Choose a location with a regular .anyimage directory")
    return root


def inspect_installation(root):
    status = runtime.inspect_installation(root)
    missing = []
    for key in DEFAULT_MODEL_KEYS:
        model = get_downloadable_model(key)
        if not model_files_installed(root, model):
            missing.append(key)
    return {**status, "missing_models": tuple(missing)}


def draw_ai_setup(layout, status=None, *, model=None):
    """Offer setup for one selected model or the full default installation."""
    if model is None:
        status = status or ai_status()
        environment_ready = status["environment_ready"]
        ready = status["ready"]
    else:
        environment_ready = runtime.is_ready()
        ready = environment_ready and model_available(model)
    if ready:
        return True
    if not environment_ready:
        layout.operator(SetupAIServer.bl_idname, icon="IMPORT")
    elif model is None or model in DEFAULT_MODEL_KEYS:
        layout.operator(DownloadRequiredModels.bl_idname, icon="IMPORT")
    else:
        layout.operator(DownloadModel.bl_idname, icon="IMPORT").model = model
    return False


def format_download_size(size):
    return f"{size / 1_000_000:.0f} MB"


def model_download_size(model_key):
    model = get_downloadable_model(model_key)
    return sum(size for _path, size, _checksum in model.files)


def setup_ai_server(location=None, *, use_mirror=False, on_done=None):
    """Return the BlendJob setup Operation. Required model downloads follow setup."""
    check_online_access(None)
    target = server_location() if location is None else server_root(location)
    return runtime.setup(target=str(target), mirror=use_mirror, online=bpy.app.online_access, on_done=on_done)


def download_model(model, *, on_done=None):
    """Return a Job that downloads one model and returns its catalog key."""
    return runtime.submit(_download_model_job(model), on_done=on_done)


def _download_model_job(model, context=None):
    if not check_online_access(context):
        return
    require_environment()
    get_downloadable_model(model)
    yield from runtime.call("download_model", {"model": model})
    return model


def download_required_models(*, on_done=None):
    """Return a Job that installs missing default models and returns the downloaded keys."""
    return runtime.submit(_download_required_models_job(), on_done=on_done)


def _download_required_models_job(context=None):
    if not check_online_access(context):
        return
    require_environment()
    return (yield from request_required_models(runtime))


def unload_models(*, on_done=None):
    """Free the idle server's model cache and return the BlendJob Operation."""
    if runtime.state() != "IDLE":
        raise RuntimeError("The server must be idle to unload models")
    return runtime.clear_resource("model_manager", on_done=on_done)


class SetupAIServer(bpy.types.Operator):
    bl_idname = "anyimage.setup_ai_server"
    bl_label = "Set Up Server"
    bl_description = "Install the environment and required AI models"

    def execute(self, context):
        if not bpy.app.online_access:
            self.report({"WARNING"}, bpy.app.translations.pgettext_rpt(ONLINE_ACCESS_HINT))
            return {"CANCELLED"}
        try:
            setup_ai_server(self.location, use_mirror=self.use_mirror)
        except (OSError, RuntimeError, ValueError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        return {"FINISHED"}

    location: bpy.props.StringProperty(
        name="Server Location",
        description="Choose .anyimage, a folder inside it, or a parent folder for a new installation",
        subtype="DIR_PATH", options={"SKIP_SAVE"},
    )

    use_mirror: bpy.props.BoolProperty(
        name="Use China Mirror",
        description="Download Python and packages from China mirrors",
        default=False,
    )

    @classmethod
    def poll(cls, _context):
        return runtime.state() == "UNAVAILABLE"

    def invoke(self, context, _event):
        if not check_online_access(context):
            return {"CANCELLED"}
        self._location_preview = None
        self.location = str(server_location().parent)
        return context.window_manager.invoke_props_dialog(
            self, width=520, confirm_text="Continue"
        )

    def _inspect_location(self):
        preview = getattr(self, "_location_preview", None)
        if preview is None or preview[0] != self.location:
            try:
                target = server_root(self.location)
                preview = (self.location, target, inspect_installation(target), "")
            except (OSError, ValueError) as error:
                preview = (self.location, None, None, str(error))
            self._location_preview = preview
        return preview

    def check(self, _context):
        self._inspect_location()
        return True

    def draw(self, _context):
        layout = self.layout
        layout.prop(self, "location")
        _, target, status, error = self._inspect_location()
        if error:
            layout.label(text=error, icon="ERROR")
            return
        layout.label(text=str(target), icon="FILE_FOLDER")
        if not status["environment_ready"]:
            required_size = sum(model_download_size(key) for key in status["missing_models"])
            layout.label(
                text="Set up AI features for depth, background removal and upscaling."
            )
            layout.label(
                text=bpy.app.translations.pgettext_iface(
                    "Downloads the runtime and required models ({size} for models)."
                ).format(size=format_download_size(required_size)),
                translate=False,
            )
            layout.separator(type="LINE")
            layout.prop(self, "use_mirror")
            return

        if not status["missing_models"]:
            layout.label(text="Use existing AI Server installation.", icon="CHECKMARK")
            return

        labels = [get_downloadable_model(key).label for key in status["missing_models"]]
        missing_size = sum(
            model_download_size(model_key)
            for model_key in status["missing_models"]
        )
        layout.label(text="AI Environment", icon="CHECKMARK")
        layout.label(
            text=bpy.app.translations.pgettext_iface("Download: {models}").format(models=", ".join(labels)),
            translate=False,
        )
        layout.label(
            text=bpy.app.translations.pgettext_iface("{size} · Usually 2–10 minutes.").format(
                size=format_download_size(missing_size),
            ),
            translate=False,
        )


class OpenAIEnvironmentSettings(bpy.types.Operator):
    bl_idname = "anyimage.open_ai_environment_settings"
    bl_label = "Settings"
    bl_description = "Open the Any Image add-on preferences"

    def execute(self, context):
        result = bpy.ops.screen.userpref_show("INVOKE_DEFAULT", section="ADDONS")
        if "FINISHED" not in result:
            return {"CANCELLED"}
        for window in context.window_manager.windows:
            for area in window.screen.areas:
                if area.type != "PREFERENCES":
                    continue
                with context.temp_override(window=window, area=area):
                    bpy.ops.preferences.addon_show(module=ADDON_PACKAGE)
                return {"FINISHED"}
        return {"FINISHED"}


class DownloadModel(JobOperator, bpy.types.Operator):
    bl_idname = "anyimage.download_model"
    bl_label = "Download Model"
    starting_message = "Starting model download"

    model: bpy.props.StringProperty(options={"HIDDEN", "SKIP_SAVE"})

    def run(self, context):
        yield from _download_model_job(self.model, context)


class DownloadRequiredModels(JobOperator, bpy.types.Operator):
    bl_idname = "anyimage.download_required_models"
    bl_label = "Download Required Models"
    starting_message = "Starting required model downloads"

    def run(self, context):
        yield from _download_required_models_job(context)


class UnloadModels(bpy.types.Operator):
    bl_idname = "anyimage.unload_models"
    bl_label = "Unload Models"
    bl_description = "Free memory used by AI models to keep viewport and rendering responsive"

    @classmethod
    def poll(cls, _context):
        return runtime.state() == "IDLE"

    def execute(self, _context):
        unload_models()
        return {"FINISHED"}
