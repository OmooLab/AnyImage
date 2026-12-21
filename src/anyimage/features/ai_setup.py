from math import ceil
from pathlib import Path

import bpy

from ..preferences import ADDON_PACKAGE, server_location
from ..runtime import (
    ENVIRONMENT_DOWNLOAD_MB, ONLINE_ACCESS_HINT, JobOperator, download_model_job, missing_default_models,
    require_online_access, runtime,
)
from ..server.model_catalog import get_downloadable_model


def check_online_access(context):
    if bpy.app.online_access:
        return True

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


def setup_ai_server(location=None, *, use_mirror=False, on_done=None):
    """Set up the environment and queue any missing default models."""
    require_online_access()
    target = server_root(location) if location is not None else None
    return runtime.setup(target=target, mirror=use_mirror, on_done=on_done)


def download_model(model, *, on_done=None):
    """Return a Job that downloads one model and returns its catalog key."""
    return runtime.submit(download_model_job(model), on_done=on_done)


def unload_models(*, on_done=None):
    """Free the idle server's model cache and return the BlendJob Operation."""
    if runtime.state() != "IDLE":
        raise RuntimeError("The server must be idle to unload models")
    return runtime.clear_resource("model_manager", on_done=on_done)


class SetupAIServer(bpy.types.Operator):
    bl_idname = "anyimage.setup_ai_server"
    bl_label = "Set Up Server"
    bl_description = "Set up the AI environment"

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
        description="Choose an installation folder or an existing .anyimage folder",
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
            self, width=520, confirm_text="Continue", text_ctxt="AnyImage"
        )

    def _inspect_location(self):
        preview = getattr(self, "_location_preview", None)
        if preview is None or preview[0] != self.location:
            try:
                target = server_root(self.location)
                ready = runtime.inspect_installation(target)["environment_ready"]
                model_bytes = sum(
                    size for key in missing_default_models(target)
                    for _, size, _ in get_downloadable_model(key).files
                )
                download_mb = model_bytes / 1_000_000 + (0 if ready else ENVIRONMENT_DOWNLOAD_MB)
                preview = (self.location, target, ready, download_mb, "")
            except (OSError, ValueError) as error:
                preview = (self.location, None, False, 0, str(error))
            self._location_preview = preview
        return preview

    def check(self, _context):
        self._inspect_location()
        return True

    def draw(self, _context):
        layout = self.layout
        layout.prop(self, "location")
        _, target, ready, download_mb, error = self._inspect_location()
        if error:
            layout.label(text=error, icon="ERROR")
            return
        layout.label(text=str(target), icon="FILE_FOLDER", translate=False)
        if not download_mb:
            layout.label(text="Use existing environment. No download needed.", icon="CHECKMARK")
            return

        # Estimate at 1 MB/s plus a minute for environment setup.
        minutes = ceil(download_mb / 60) + (0 if ready else 1)
        message = (
            "Use existing environment (about {size:.0f} MB to download, {minutes} min)"
            if ready else "Set up environment (about {size:.0f} MB to download, {minutes} min)"
        )
        layout.label(text=bpy.app.translations.pgettext_iface(message).format(
            size=download_mb, minutes=minutes,
        ), translate=False)
        if not ready:
            layout.separator(type="LINE")
            layout.prop(self, "use_mirror")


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

    @classmethod
    def poll(cls, _context):
        return runtime.can_submit()

    def invoke(self, context, _event):
        if not check_online_access(context):
            return {"CANCELLED"}
        return self.execute(context)

    def run(self, context):
        yield from download_model_job(self.model)


class UnloadModels(bpy.types.Operator):
    bl_idname = "anyimage.unload_models"
    bl_label = "Unload Models"
    bl_description = "Free memory used by loaded models"

    @classmethod
    def poll(cls, _context):
        return runtime.state() == "IDLE"

    def execute(self, _context):
        unload_models()
        return {"FINISHED"}
