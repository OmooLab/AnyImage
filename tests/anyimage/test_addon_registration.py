from types import SimpleNamespace
from pathlib import Path
import sys
from unittest.mock import patch
from tests.support.blender import BlenderTestCase


def test_ai_environment_is_recognized_offline(tmp_path):
    import json
    from blendjob.environment import environment_python, resolved_packages
    from anyimage.runtime import ENVIRONMENT, runtime

    python = environment_python(tmp_path)
    python.parent.mkdir(parents=True, exist_ok=True)
    python.touch()
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"python": "3.12", "packages": []}))
    assert not runtime.inspect_installation(tmp_path)["environment_ready"]
    manifest.write_text(json.dumps({"python": "3.12", "packages": [*resolved_packages(ENVIRONMENT), "extra==1"]}))
    assert runtime.inspect_installation(tmp_path)["environment_ready"]


class AddonRegistrationTest(BlenderTestCase):
    def test_runtime_defaults_preserve_lightweight_backend_boundary(self):
        runtime = self.anyimage.runtime
        entrypoint = Path(self.anyimage.__file__).parent / "server" / "__init__.py"
        self.assertEqual(runtime._config.server_entrypoint, f"{entrypoint.resolve()}:server")
        self.assertIs(runtime.root_setting, self.anyimage.preferences.server_location)
        self.assertEqual(runtime.config["progress_width"], 15)
        self.assertTrue(runtime.config["progress_cursor"])
        self.assertIn("anyimage.server.model_catalog", sys.modules)
        self.assertNotIn("anyimage.server.model_manager", sys.modules)
        self.assertNotIn("anyimage.server.functions", sys.modules)

    def test_import_does_not_add_addon_directories_to_sys_path(self):
        self.assertEqual(self.paths_after_import, self.paths_before_import)


    def test_image_edit_tools_and_operators_are_registered(self):
        for addon in (self.anyimage, self.lite_addon):
            for tool, operator, entry in (
                (addon.FrameTool, addon.Frame, addon.FrameGesture),
                (addon.MaskTool, addon.Mask, addon.Mask),
                (addon.RectifyTool, addon.Rectify, addon.Rectify),
                (addon.CutoutTool, addon.Cutout, addon.CutoutGesture),
            ):
                with self.subTest(addon=addon.__name__, tool=tool.__name__):
                    self.assertIn(operator, addon.CLASSES)
                    self.assertIn(entry, addon.CLASSES)
                    self.assertNotIn(tool, addon.CLASSES)
                    self.assertEqual(tool.bl_idname, operator.bl_idname)
                    self.assertEqual(tool.bl_operator, entry.bl_idname)
            self.assertEqual(addon.Mask.bl_options, {"UNDO"})
            self.assertEqual(addon.Frame.bl_options, {"INTERNAL", "UNDO"})
            self.assertIn(addon.ExtractFrames, addon.CLASSES)
            self.assertIn(addon.CleanUnusedSequences, addon.CLASSES)
            self.assertIn(addon.MatchColorSequence, addon.CLASSES)
        self.assertIn(self.anyimage.CutoutAI, self.anyimage.CLASSES)
        self.assertNotIn(self.anyimage.CutoutAI, self.lite_addon.CLASSES)
        self.assertIn(self.anyimage.GenerateTripoModel, self.anyimage.CLASSES)
        self.assertNotIn(self.anyimage.GenerateTripoModel, self.lite_addon.CLASSES)
        self.assertIn("cutout_model", self.anyimage.Settings.__annotations__)
        self.assertNotIn("cutout_model", self.lite_addon.SettingsLite.__annotations__)

    def test_running_jobs_pass_escape_to_the_active_tool(self):
        event = SimpleNamespace(type="ESC", value="PRESS")
        for operator_type in self.anyimage.CLASSES:
            if issubclass(operator_type, self.anyimage.runtime.JobOperator):
                with self.subTest(operator=operator_type.bl_idname):
                    operator = operator_type()
                    operator._job = SimpleNamespace(done=False)
                    self.assertEqual(operator.modal(None, event), {"PASS_THROUGH"})

    def test_image_tool_keymaps_keep_native_object_selection(self):
        for tool, events in (
            (self.tools.FrameTool, ["CLICK_DRAG"]),
            (self.tools.RectifyTool, ["PRESS"]),
            (self.tools.MaskTool, ["PRESS", "CLICK_DRAG"]),
            (self.tools.CutoutTool, ["PRESS", "CLICK_DRAG"]),
        ):
            bindings = tool.bl_keymap
            self.assertEqual([event["value"] for op, event, _ in bindings if op == tool.bl_operator], events)
            select, toggle = bindings[-2:]
            self.assertEqual(select, ("view3d.select", {"type": "LEFTMOUSE", "value": "CLICK"},
                                      {"properties": [("deselect_all", True)]}))
            self.assertTrue(toggle[1]["shift"])

    def test_mask_tool_settings_follow_the_active_gesture(self):
        mask_tool = self.tools.MaskTool
        settings_value = SimpleNamespace(
            mask_gesture="LASSO",
            mask_mode="SET",
            mask_radius=25,
        )
        context = SimpleNamespace(
            scene=SimpleNamespace(anyimage_settings=settings_value)
        )
        drawn_settings = []
        layout = SimpleNamespace(
            prop=lambda _settings, name, **_options: drawn_settings.append(name)
        )
        mask_tool.draw_settings(context, layout, None)
        self.assertEqual(drawn_settings, ["mask_gesture", "mask_mode"])
        settings_value.mask_gesture = "BRUSH"
        drawn_settings.clear()
        mask_tool.draw_settings(context, layout, None)
        self.assertEqual(
            drawn_settings,
            ["mask_gesture", "mask_mode", "mask_radius"],
        )
        settings_value.mask_gesture = "POLYLINE"
        drawn_settings.clear()
        mask_tool.draw_settings(context, layout, None)
        self.assertEqual(drawn_settings, ["mask_gesture", "mask_mode"])


    def test_tool_registration_and_removal_handle_a_tuple_toolbar(self):
        group = (object(), object())
        existing = (group, None, object())
        tools = {"EDIT_MESH": group}
        toolbar = SimpleNamespace(_tools=tools)

        def register_tool(tool, **_options):
            tools["OBJECT"].extend((tool,))

        def unregister_tool(tool):
            tools["OBJECT"].remove(tool)

        with (
            patch.object(self.fake_bpy.types, "VIEW3D_PT_tools_active", toolbar, create=True),
            patch.object(self.fake_bpy.utils, "register_tool", register_tool),
            patch.object(self.fake_bpy.utils, "unregister_tool", unregister_tool),
        ):
            for addon in (self.anyimage, self.lite_addon):
                with self.subTest(addon=addon.__name__):
                    tools["OBJECT"] = existing
                    addon.register()
                    expected = list(existing) + [tool for tool, _ in addon.TOOLS]
                    self.assertEqual(tools["OBJECT"], expected)

                    tools["OBJECT"] = tuple(tools["OBJECT"])
                    addon.unregister()
                    self.assertEqual(tools["OBJECT"], list(existing))
                    self.assertIs(tools["EDIT_MESH"], group)

    def test_mutable_object_toolbar_keeps_its_identity(self):
        existing = [object()]
        toolbar = SimpleNamespace(_tools={"OBJECT": existing})
        with patch.object(self.fake_bpy.types, "VIEW3D_PT_tools_active", toolbar, create=True):
            self.tools.ensure_mutable_object_tools()
        self.assertIs(toolbar._tools["OBJECT"], existing)

    def test_registration_and_reverse_cleanup_preserve_other_addons(self):
        self.assertIn(
            self.keymaps.PasteClipboardImage,
            self.anyimage.CLASSES,
        )
        existing_context_draw = object()
        existing_outliner_draw = object()
        existing_node_draw = object()
        self.context_menu_draws.append(existing_context_draw)
        self.outliner_menu_draws.append(existing_outliner_draw)
        self.node_menu_draws.append(existing_node_draw)

        self.anyimage.register()
        self.assertIs(
            self.registered_translations[self.anyimage.__package__],
            self.anyimage.TRANSLATIONS,
        )
        for cls in (self.anyimage.SeamlessGroupMenu, self.anyimage.SeamlessGroupsPanel,
                    self.anyimage.CreateSeamlessGroup, self.anyimage.SetSeamlessGroup):
            self.assertIn(cls, self.registered)
            self.assertIn(cls, self.lite_addon.CLASSES)
        self.assertIn(self.anyimage.redraw_seamless_groups, self.fake_bpy.app.handlers.depsgraph_update_post)
        cache = self.anyimage.features.color_match.reference
        self.assertIn(cache.clear_color_references, self.fake_bpy.app.handlers.load_post)
        registered_ids = {getattr(cls, "bl_idname", None) for cls in self.registered}
        self.assertTrue({
            "anyimage.cancel_job", "anyimage.setup_server", "anyimage.start_server", "anyimage.open_storage",
        } <= registered_ids)
        self.assertEqual(
            self.registered_tools,
            [
                (
                    self.anyimage.CutoutTool,
                    {
                        "separator": True,
                    },
                ),
                (
                    self.tools.FrameTool,
                    {
                        "after": {self.tools.CutoutTool.bl_idname},
                        "group": True,
                    },
                ),
                (
                    self.tools.MaskTool,
                    {
                        "after": {self.tools.FrameTool.bl_idname},
                        "separator": False,
                    },
                ),
                (
                    self.tools.RectifyTool,
                    {
                        "after": {self.tools.MaskTool.bl_idname},
                        "separator": False,
                    },
                ),
            ],
        )
        self.assertEqual(len(self.status_bar_draws), 1)
        self.assertEqual(
            self.context_menu_draws[:2],
            [
                self.anyimage.draw_image_object_context_menu,
                self.anyimage.draw_image_context_menu,
            ],
        )
        self.assertEqual(self.outliner_menu_draws, [existing_outliner_draw])

        self.assertEqual(self.node_menu_draws, [self.anyimage.draw_texture_node_context_menu, existing_node_draw])
        self.assertIn(self.anyimage.TextureNodeMenu, self.registered)
        self.assertIn(self.anyimage.ObjectMenu, self.registered)
        self.assertIn(self.anyimage.ColorMatchPanel, self.registered)

        unregister_order = []
        original_unregister = self.fake_bpy.utils.unregister_class
        def unregister(cls):
            unregister_order.append(cls)
            original_unregister(cls)
        with patch.object(self.fake_bpy.utils, "unregister_class", side_effect=unregister):
            self.anyimage.unregister()
        self.assertEqual(
            [cls for cls in unregister_order if cls in self.anyimage.CLASSES],
            list(reversed(self.anyimage.CLASSES)),
        )
        self.assertEqual(self.registered, [])
        self.assertEqual(self.registered_translations, {})
        self.assertEqual(self.fake_bpy.app.handlers.load_post, [])
        self.assertEqual(self.fake_bpy.app.handlers.undo_post, [])
        self.assertEqual(self.fake_bpy.app.handlers.redo_post, [])
        self.assertEqual(self.fake_bpy.app.handlers.depsgraph_update_post, [])
        self.assertEqual(self.registered_tools, [])
        self.assertEqual(self.status_bar_draws, [])
        self.assertEqual(self.context_menu_draws, [existing_context_draw])
        self.assertEqual(self.outliner_menu_draws, [existing_outliner_draw])
        self.assertEqual(self.node_menu_draws, [existing_node_draw])
        self.anyimage.register()
        self.assertEqual(self.node_menu_draws, [self.anyimage.draw_texture_node_context_menu, existing_node_draw])
        self.anyimage.unregister()
        self.assertEqual(self.node_menu_draws, [existing_node_draw])
