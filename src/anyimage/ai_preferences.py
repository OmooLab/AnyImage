import platform
import sys

import bpy

from .preferences import ADDON_PACKAGE, DEFAULT_ROOT, PreferencesLite, addon_preferences
from .features.ai_setup import DownloadModel, SetupAIServer
from .runtime import model_status, runtime
from .server.model_catalog import (
    BACKGROUND_MODELS,
    MOGE_MODELS,
    DEFAULT_BACKGROUND_MODEL_KEY,
    DEFAULT_GEOMETRY_MODEL_KEY,
    DEFAULT_UPSCALE_MODEL_KEY,
    UPSCALE_MODELS,
)

DEFAULT_MAX_AI_INPUT_SIZE = 2048
MIN_MAX_AI_INPUT_SIZE = 256
MAX_MAX_AI_INPUT_SIZE = 8192
DEVICE_LABELS = {
    "directml": ("DirectML", "Windows GPU (DirectML)"),
    "coreml": ("CoreML", "Apple CoreML"),
    "cpu": ("CPU", "CPU"),
}
MODEL_PROPERTIES = {
    "geometry_model": (MOGE_MODELS, DEFAULT_GEOMETRY_MODEL_KEY, "Depth & Normal Model"),
    "background_model": (BACKGROUND_MODELS, DEFAULT_BACKGROUND_MODEL_KEY, "Remove Background"),
    "upscale_model": (UPSCALE_MODELS, DEFAULT_UPSCALE_MODEL_KEY, "Upscale Image"),
}


def model_items(models):
    return tuple(
        (model.key, f"{model.tier} | {model.label}", model.description, model.enum_value)
        for model in models.values()
    )


def configured_model(property_name, preferences=None):
    if preferences is None:
        preferences = addon_preferences()
    models, default, _ = MODEL_PROPERTIES[property_name]
    model = getattr(preferences, property_name, default)
    if model not in models:
        setattr(preferences, property_name, default)
        return default
    return model


def cutout_model(context, model=None):
    """Resolve a single Cutout request without changing the scene or preferences."""
    if model is not None:
        if model not in MOGE_MODELS:
            raise ValueError(f"Unsupported Cutout model: {model}")
        return model
    selected = context.scene.anyimage_settings.cutout_model
    return selected if selected in MOGE_MODELS else configured_model("geometry_model")


def configured_device():
    return getattr(addon_preferences(), "device", "AUTO").lower()


def tripo_enabled(context=None):
    return getattr(addon_preferences(context), "enable_tripo", False)


def configured_tripo_api_key():
    preferences = addon_preferences()
    if not getattr(preferences, "enable_tripo", False):
        raise ValueError("Enable Tripo in Experimental Features")
    key = preferences.tripo_api_key.strip()
    if not key:
        raise ValueError("Set the Tripo API Key in Any Image preferences under Cutout")
    return key


def configured_max_ai_input_size(context=None):
    preferences = addon_preferences(context)
    value = int(getattr(preferences, "max_ai_input_size", DEFAULT_MAX_AI_INPUT_SIZE))
    return min(max(value, MIN_MAX_AI_INPUT_SIZE), MAX_MAX_AI_INPUT_SIZE)


def supports_coreml():
    return sys.platform == "darwin" and platform.machine().lower() in {
        "arm64",
        "aarch64",
    }


def supported_devices():
    if sys.platform == "win32":
        return ["directml", "cpu"]
    return ["cpu", "coreml"] if supports_coreml() else ["cpu"]


def device_enum_items(_owner, _context):
    return [
        (name.upper(), *DEVICE_LABELS[name], index)
        for index, name in enumerate(supported_devices())
    ]


def geometry_model_items(_owner, _context):
    return [
        (
            model.key,
            f"{model.tier} | {model.label}",
            bpy.app.translations.pgettext_tip("{description}; license: {license}").format(
                description=bpy.app.translations.pgettext_tip(model.description),
                license=model.license_name,
            ),
            model.enum_value,
        )
        for model in MOGE_MODELS.values()
    ]


class Preferences(PreferencesLite):
    bl_idname = ADDON_PACKAGE

    enable_tripo: bpy.props.BoolProperty(
        name="Tripo",
        description="Generate textured models from Cutout selections using the paid Tripo API",
        default=False,
    )
    tripo_api_key: bpy.props.StringProperty(
        name="Tripo API Key", subtype="PASSWORD", options={"HIDDEN"},
    )
    tripo_skip_confirmation: bpy.props.BoolProperty(
        name="Don't Ask Again",
        description="Skip confirmation before uploading the selection and spending Tripo credits",
        default=False,
    )

    storage_root: bpy.props.StringProperty(
        name="Server Root Folder",
        description=(
            "Choose where Any Image stores its AI environment, downloaded models, and job files."
        ),
        subtype="DIR_PATH",
        options={"HIDDEN"},
        default=str(DEFAULT_ROOT),
    )

    use_mirror: bpy.props.BoolProperty(
        name="Use China Mirror",
        description="Download Python, packages, and AI models from mirrors in China",
        default=False,
    )

    device: bpy.props.EnumProperty(
        name="AI Processing Device",
        description=("Choose the CPU or GPU used to run AI models."),
        items=device_enum_items,
        default=0,
    )

    upscale_model: bpy.props.EnumProperty(
        name="Upscale Image Model",
        description="Model used to upscale images",
        items=model_items(UPSCALE_MODELS),
        default=DEFAULT_UPSCALE_MODEL_KEY,
    )

    max_ai_input_size: bpy.props.IntProperty(
        name="Maximum AI Input Size",
        description="Limit the longest input edge for depth and normal generation and upscaling",
        default=DEFAULT_MAX_AI_INPUT_SIZE,
        min=MIN_MAX_AI_INPUT_SIZE,
        max=MAX_MAX_AI_INPUT_SIZE,
        step=256,
        subtype="PIXEL",
    )

    background_model: bpy.props.EnumProperty(
        name="Remove Background Model",
        description="Model used to remove image backgrounds",
        items=model_items(BACKGROUND_MODELS),
        default=DEFAULT_BACKGROUND_MODEL_KEY,
    )

    geometry_model: bpy.props.EnumProperty(
        name="Depth & Normal Model",
        description="Choose the AI model used to generate depth and surface normals.",
        items=geometry_model_items,
        default=0,
    )

    geometry_resolution_level: bpy.props.IntProperty(
        name="MoGe Resolution Level",
        description="Higher levels capture finer detail but use more time and memory",
        default=3,
        min=0,
        max=9,
    )

    geometry_refine_steps: bpy.props.IntProperty(
        name="MoGe 3 Refine Steps",
        description="Number of geometry refinement steps after the initial prediction",
        default=1,
        min=0,
    )

    def draw(self, _context):
        layout = self.layout
        server = self._draw_box(layout, "Server")
        server.prop(self, "use_mirror")
        if runtime.draw_storage_controls(server, setup_operator=SetupAIServer.bl_idname):
            models = model_status()
            ai = self._draw_box(layout, "AI")
            ai.prop(self, "device")
            ai.prop(self, "max_ai_input_size")
            ai.separator(type="LINE")
            for name, (_, _, label) in MODEL_PROPERTIES.items():
                key = configured_model(name, self)
                split = ai.split(factor=0.58, align=True)
                split.column(align=True).prop(self, name, text="")
                self._draw_model_status(split.column(align=True), models.get(key), label)
            ai.prop(self, "geometry_resolution_level")
            if self.geometry_model == "MOGE3_VITL":
                ai.prop(self, "geometry_refine_steps")

        experimental = self._draw_box(layout, "Experimental Features")
        experimental.prop(self, "enable_tripo")
        super().draw(_context)

    def _draw_cutout(self, tools):
        super()._draw_cutout(tools)
        if self.enable_tripo:
            tools.prop(self, "tripo_api_key")
            tools.prop(self, "tripo_skip_confirmation")

    @staticmethod
    def _draw_model_status(layout, model, ready_label):
        row = layout.row(align=True)
        if model is None:
            row.label(text="Unavailable", icon="ERROR")
            return
        error = model.get("validation_error")
        if error:
            row.label(text="Validation failed", icon="ERROR")
        elif model.get("installed"):
            row.label(text=ready_label, icon="CHECKMARK")
            return
        row.operator_context = "INVOKE_DEFAULT"
        operator = row.operator(
            DownloadModel.bl_idname,
            text="Download Again" if error else "Download",
            icon="IMPORT",
        )
        operator.model = model["key"]
