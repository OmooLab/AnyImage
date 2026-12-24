from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from tests.support.blender import BlenderTestCase


class RecordingLayout:
    """Minimal Blender layout that records the properties and operators drawn."""

    enabled = True

    def __init__(self):
        self.properties = []
        self.operators = []
        self.labels = []

    def prop(self, _owner, name, **_options):
        self.properties.append(name)

    def operator(self, identifier, **_options):
        operator = SimpleNamespace(model="", options=_options)
        self.operators.append((identifier, operator))
        return operator

    def box(self):
        return self

    def row(self, **_options):
        return self

    def split(self, **_options):
        return self

    def column(self, **_options):
        return self

    def label(self, **options):
        self.labels.append(options)

    def separator(self, **_options):
        return None


class PreferencesTest(BlenderTestCase):
    def test_base_preferences_draw_only_tool_settings(self):
        preferences = self.anyimage.preferences.PreferencesLite()
        self.assertTrue(preferences.__annotations__["auto_material_preview"]["default"])
        self.assertEqual(preferences.__annotations__["color_compensation"]["default"], 0.3)
        preferences.layout = RecordingLayout()
        preferences.draw(None)
        self.assertEqual(preferences.layout.properties, [
            "auto_material_preview", "color_compensation", "max_frame_resolution", "min_cutout_relative_edge_length",
            "cutout_boundary_padding", "balloon_profile_algorithm",
        ])

    def test_device_choices_follow_anyimage_platform_support(self):
        properties = self.anyimage.ai_preferences
        for system, architecture, expected in (
            ("darwin", "arm64", ["cpu", "coreml"]),
            ("darwin", "aarch64", ["cpu", "coreml"]),
            ("darwin", "x86_64", ["cpu"]),
            ("win32", "AMD64", ["directml", "cpu"]),
            ("linux", "x86_64", ["cpu"]),
        ):
            with (
                self.subTest(system=system, architecture=architecture),
                patch.object(properties.sys, "platform", system),
                patch.object(properties.platform, "machine", return_value=architecture),
            ):
                self.assertEqual(properties.supported_devices(), expected)

    def test_background_tiers(self):
        preferences = self.anyimage.ai_preferences
        models, default, _ = preferences.MODEL_PROPERTIES["background_model"]
        self.assertEqual(default, "BIREFNET_LITE")
        self.assertEqual([(item[0], item[1]) for item in preferences.model_items(models)], [
            ("BIREFNET_LITE", "Base | BiRefNet Lite"),
            ("BEN3", "Pro | BEN3"),
        ])

    def test_model_preferences_keep_valid_choices_and_reset_unknown_keys(self):
        stored = self.fake_bpy.context.preferences.addons["anyimage"].preferences
        reader = self.anyimage.ai_preferences.configured_model
        for attribute, valid, default in (
            ("geometry_model", "MOGE3_VITL", "MOGE2_VITS_NORMAL"),
            ("background_model", "BEN3", "BIREFNET_LITE"),
            ("upscale_model", "REALESRGAN_X4PLUS", "REALESRGAN_GENERAL_WDN_X4V3"),
        ):
            setattr(stored, attribute, valid)
            self.assertEqual(reader(attribute, stored), valid)
            setattr(stored, attribute, "UNKNOWN")
            self.assertEqual(reader(attribute, stored), default)
            self.assertEqual(getattr(stored, attribute), default)


    def test_numeric_preferences_clamp_to_supported_ranges(self):
        module = self.anyimage.preferences
        preferences = self.fake_bpy.context.preferences.addons["anyimage"].preferences
        cases = (
            (self.anyimage.ai_preferences.configured_max_ai_input_size, "max_ai_input_size", (10000, 1), (8192, 256)),
            (module.configured_max_frame_resolution, "max_frame_resolution", (10000, 1), (8192, 64)),
            (module.configured_cutout_boundary_padding, "cutout_boundary_padding", (3.5, 100, -1), (3.5, 4, 1)),
            (
                module.configured_min_cutout_relative_edge_length,
                "min_cutout_relative_edge_length",
                (2, 200, 0),
                (0.02, 1, 0.00001),
            ),
        )
        for reader, attribute, values, expected in cases:
            with self.subTest(attribute=attribute):
                for value, result in zip(values, expected):
                    setattr(preferences, attribute, value)
                    self.assertAlmostEqual(reader(), result)


    def test_preferences_draw_follows_ai_status(self):
        catalog = {
            key: {"key": key, "installed": False}
            for key in ("MOGE2_VITS_NORMAL", "BEN3", "HAT_GAN_X4_SHARPER")
        }
        setup = self.draw_preferences("UNAVAILABLE", {})
        self.assertEqual(setup.labels[0]["text"], "Server")
        self.assertEqual(setup.properties[0], "use_mirror")
        self.assertIn("enable_tripo", setup.properties)
        tripo = ["tripo_api_key", "tripo_skip_confirmation"]
        self.assertTrue(set(tripo).isdisjoint(setup.properties))
        enabled = self.draw_preferences("UNAVAILABLE", {}, enable_tripo=True)
        self.assertEqual(enabled.properties[-3:], ["balloon_profile_algorithm", *tripo])
        properties = self.anyimage.Preferences.__annotations__
        self.assertEqual(properties["use_mirror"]["name"], "Use China Mirror")
        self.assertFalse(properties["use_mirror"]["default"])
        self.assertFalse(properties["enable_tripo"]["default"])
        self.assertEqual(properties["tripo_api_key"]["subtype"], "PASSWORD")
        self.assertFalse(properties["tripo_skip_confirmation"]["default"])
        self.assertEqual([name for name, _ in setup.operators], ["anyimage.setup_ai_server"])
        self.assertFalse(any(label.get("icon") == "FILE_FOLDER" for label in setup.labels))

        installed = self.draw_preferences("IDLE", catalog)
        self.assertIn("use_mirror", installed.properties)
        self.assertIn(
            {"text": str(self.anyimage.runtime.root()), "icon": "FILE_FOLDER", "translate": False},
            installed.labels,
        )
        self.assertNotIn("AI Environment", [label.get("text") for label in installed.labels])
        self.assertEqual([(name, op.options) for name, op in installed.operators[:3]], [
            ("anyimage.open_storage", {"text": "", "icon": "FILE_FOLDER"}),
            ("anyimage.migrate_storage", {}),
            ("anyimage.clear_storage", {"text": "", "icon": "TRASH"}),
        ])
        downloads = [
            operator.model
            for identifier, operator in installed.operators
            if identifier == "anyimage.download_model"
        ]
        self.assertEqual(
            downloads,
            ["MOGE2_VITS_NORMAL", "BEN3", "HAT_GAN_X4_SHARPER"],
        )

    def test_installed_model_shows_only_checkmark_and_label(self):
        from unittest.mock import Mock

        for name, expected in (("background_model", "Remove Background"), ("upscale_model", "Upscale Image")):
            layout = Mock()
            _, _, label = self.anyimage.ai_preferences.MODEL_PROPERTIES[name]
            self.anyimage.Preferences._draw_model_status(layout, {"installed": True}, label)
            layout.row.return_value.label.assert_called_once_with(text=expected, icon="CHECKMARK")

    def test_installed_invalid_model_draw_offers_local_repair(self):
        import tempfile
        import hashlib
        from dataclasses import replace
        from unittest.mock import Mock

        properties = self.runtime
        spec = replace(properties.model_catalog.BEN3, files=(("ben3.onnx", 4, "checksum"),))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "models" / spec.directory_name / "ben3.onnx"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"bad!")
            state = {"resources": {"model_manager": {"validation_errors": {spec.key: "Checksum mismatch"}}}}
            with (
                patch.dict(properties.model_catalog.DOWNLOADABLE_MODELS, {spec.key: spec}, clear=True),
                patch.object(properties.runtime, "root", return_value=root),
                patch.object(properties.runtime.server, "snapshot", state),
                patch.object(properties.runtime.server.control, "send", side_effect=AssertionError("UI contacted server")),
                patch.object(hashlib, "file_digest", side_effect=AssertionError("UI hashed files")),
                patch.object(properties.runtime, "state", return_value="IDLE"),
            ):
                record = self.anyimage.ai_status()["models"][spec.key]
                self.assertTrue(record["installed"])
                self.assertEqual(record["validation_error"], "Checksum mismatch")
                layout = Mock()
                operator = layout.row.return_value.operator.return_value
                self.anyimage.Preferences._draw_model_status(layout, record, "Remove Background")
                self.assertEqual(operator.model, spec.key)
                self.assertEqual(layout.row.return_value.operator_context, "INVOKE_DEFAULT")
                self.assertEqual(layout.row.return_value.operator.call_args.kwargs["text"], "Download Again")


    def draw_preferences(self, state, catalog, enable_tripo=False):
        preferences = self.anyimage.Preferences()
        preferences.enable_tripo = enable_tripo
        preferences.layout = RecordingLayout()
        preferences.geometry_model = "MOGE2_VITS_NORMAL"
        preferences.background_model = "BEN3"
        preferences.upscale_model = "HAT_GAN_X4_SHARPER"
        with (
            patch.object(self.anyimage.ai_preferences, "model_status", return_value=catalog),
            patch.object(self.anyimage.runtime, "state", return_value=state),
        ):
            preferences.draw(None)
        self.assertIn("auto_material_preview", preferences.layout.properties)
        return preferences.layout


def test_saved_server_preferences_are_used_directly(tmp_path):
    import bpy
    from anyimage.ai_preferences import Preferences
    from anyimage.preferences import configured_use_mirror, server_location

    addons = bpy.context.preferences.addons
    bpy.utils.register_class(Preferences)
    addon = addons.new()
    try:
        addon.module = Preferences.bl_idname
        preferences = addon.preferences
        assert not configured_use_mirror()
        preferences.use_mirror = True
        assert configured_use_mirror()
        custom = tmp_path / "custom" / ".anyimage"
        preferences.storage_root = str(custom)
        assert server_location() == custom
        assert not custom.exists()
    finally:
        addons.remove(addon)
        bpy.utils.unregister_class(Preferences)
