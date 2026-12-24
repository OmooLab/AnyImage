import tempfile
import weakref
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from tests.support.blender import BlenderTestCase


class AiSetupTest(BlenderTestCase):
    def test_offline_setup_only_shows_online_access_hint(self):
        operator = self.ai_setup.SetupAIServer()
        operator.report = Mock()
        manager = Mock()
        context = SimpleNamespace(window_manager=manager)
        with (
            patch.object(self.fake_bpy.app, "online_access", False),
            patch.object(self.ai_setup, "server_location") as location,
            patch.object(self.anyimage.runtime, "setup") as setup,
        ):
            self.assertEqual(operator.invoke(context, None), {"CANCELLED"})
            manager.invoke_props_dialog.assert_not_called()
            location.assert_not_called()
            menu = Mock()
            manager.popup_menu.call_args.args[0](menu, context)
            menu.layout.label.assert_called_once_with(text=self.ai_setup.ONLINE_ACCESS_HINT, icon="ERROR")
            self.assertEqual(operator.execute(context), {"CANCELLED"})
            operator.report.assert_called_once_with({"WARNING"}, self.ai_setup.ONLINE_ACCESS_HINT)
            setup.assert_not_called()

    def test_online_setup_opens_install_dialog(self):
        operator = self.ai_setup.SetupAIServer()
        manager = Mock()
        manager.invoke_props_dialog.return_value = {"RUNNING_MODAL"}
        context = SimpleNamespace(window_manager=manager)
        self.assertEqual(operator.invoke(context, None), {"RUNNING_MODAL"})
        manager.invoke_props_dialog.assert_called_once()
        manager.popup_menu.assert_not_called()

    def test_setup_checks_changed_location_before_starting(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        operator = self.ai_setup.SetupAIServer()
        operator.location = str(root / "first")
        operator.report = Mock()
        self.assertTrue(operator.check(None))
        operator.location = str(root / "second")
        target = root / "second" / ".anyimage"
        target.mkdir(parents=True)
        (target / "unrelated.txt").write_text("unrelated", encoding="utf-8")
        self.assertEqual(operator.execute(None), {"CANCELLED"})
        self.assertIn("not a BlendJob installation", operator.report.call_args.args[1])

    def test_setup_preview_checks_each_selected_location_only_once(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        operator = self.ai_setup.SetupAIServer()
        operator.layout = Mock()
        operator.location = str(root / "first/.anyimage/models")
        status = {"environment_ready": True}
        with (
            patch.object(self.anyimage.runtime, "inspect_installation", return_value=status) as inspect,
            patch.object(self.ai_setup, "missing_default_models", return_value=()) as missing,
        ):
            operator.draw(None)
            operator.draw(None)
            inspect.assert_called_once_with(root / "first/.anyimage")
            missing.assert_called_once_with(root / "first/.anyimage")
            operator.layout.label.assert_any_call(text="Use existing environment. No download needed.", icon="CHECKMARK")
            self.assertTrue(all(call.args[1] == "location" for call in operator.layout.prop.call_args_list))
            operator.location = str(root / "second/.anyimage")
            operator.draw(None)
            self.assertEqual(inspect.call_count, 2)
            inspect.assert_called_with(root / "second/.anyimage")

    def test_setup_summarizes_environment_and_missing_models_in_one_line(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        operator = self.ai_setup.SetupAIServer()
        operator.location = str(root)
        operator.layout = Mock()
        catalog = self.anyimage.TRANSLATIONS["zh_HANS"]
        with (
            patch.object(self.ai_setup, "ENVIRONMENT_DOWNLOAD_MB", 130),
            patch.object(self.runtime, "model_files_installed", side_effect=lambda _, model: model.key == "MOGE2_VITS_NORMAL"),
            patch.object(self.fake_bpy.app.translations, "pgettext_iface", side_effect=lambda text: catalog["*", text]),
        ):
            operator.draw(None)
        self.assertEqual([call.kwargs["text"] for call in operator.layout.label.call_args_list], [
            str(root / ".anyimage"), "设置运行环境，需下载约 248 MB，预计 6 分钟",
        ])
        operator.layout.prop.assert_any_call(self.ai.addon_preferences(), "use_mirror")

    def test_setup_rechecks_directory_after_preview(self):
        with tempfile.TemporaryDirectory() as directory:
            operator = self.ai_setup.SetupAIServer()
            operator.layout = Mock()
            operator.location = directory
            operator.draw(None)
            target = Path(directory) / ".anyimage"
            target.mkdir()
            (target / "unrelated.txt").write_text("unrelated", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "not a BlendJob installation"):
                self.anyimage.setup_ai_server(directory, use_mirror=True)
            self.assertFalse(self.anyimage.preferences.configured_use_mirror())

    def test_successful_setup_queues_defaults_and_preserves_completion_callback(self):
        runtime = self.anyimage.runtime
        self.assertIs(runtime.post_setup, self.runtime.prepare_models)
        done = Mock()
        with (
            patch.object(runtime, "_ensure_timer"),
            patch.object(runtime, "submit") as submit,
            patch.object(runtime, "is_ready", return_value=True),
        ):
            operation = self.anyimage.setup_ai_server(on_done=done)
            self.assertFalse(operation.parameters["mirror"])
            operation.state = "failed"
            runtime._finish_operation(operation)
            submit.assert_not_called()
            done.assert_called_once_with(operation)

            operation = self.anyimage.setup_ai_server(use_mirror=True, on_done=done)
            self.assertTrue(operation.parameters["mirror"])
            self.assertTrue(self.ai.addon_preferences().use_mirror)
            submit.assert_not_called()
            operation.state = "succeeded"
            runtime._finish_operation(operation)
            done.assert_called_with(operation)
            submit.assert_called_once()
            requests = list(submit.call_args.args[0])
            self.assertTrue(all(r.parameters["use_mirror"] for r in requests))
            self.assertEqual([(r.name, r.parameters["model"]) for r in requests], [
                ("download_model", "MOGE2_VITS_NORMAL"),
                ("download_model", "BIREFNET_LITE"),
                ("download_model", "REALESRGAN_GENERAL_WDN_X4V3"),
            ])

            self.assertIs(runtime.post_setup, self.runtime.prepare_models)

    def test_existing_environment_previews_missing_models_and_rechecks_after_setup(self):
        from blendjob.environment import environment_python, resolved_packages
        import json

        runtime = self.anyimage.runtime
        parent = Path(self.enterContext(tempfile.TemporaryDirectory()))
        target = (parent / ".anyimage").resolve()
        python = environment_python(target)
        python.parent.mkdir(parents=True)
        python.touch()
        (target / "manifest.json").write_text(json.dumps({
            "python": "3.12", "packages": resolved_packages(self.runtime.ENVIRONMENT),
        }))
        installed = {"MOGE2_VITS_NORMAL"}
        operator = self.ai_setup.SetupAIServer()
        operator.location = str(parent)
        operator.layout = Mock()
        with (
            patch.object(self.runtime, "model_files_installed",
                         side_effect=lambda root, model: root == target and model.key in installed),
            patch.object(runtime, "_ensure_timer"),
            patch.object(runtime, "submit") as submit,
        ):
            operator.draw(None)
            labels = [call.kwargs["text"] for call in operator.layout.label.call_args_list]
            self.assertEqual(labels, [
                str(target), "Use existing environment (about 118 MB to download, 2 min)",
            ])
            operator.layout.prop.assert_any_call(self.ai.addon_preferences(), "use_mirror")
            operation = self.anyimage.setup_ai_server(parent)
            self.ai.addon_preferences().storage_root = str(target)
            installed.add("BIREFNET_LITE")
            operation.state = "succeeded"
            runtime._finish_operation(operation)
            submit.assert_called_once()
            requests = list(submit.call_args.args[0])
            self.assertEqual([r.parameters["model"] for r in requests], ["REALESRGAN_GENERAL_WDN_X4V3"])

    def test_complete_models_skip_downloads_when_repairing_the_environment(self):
        runtime = self.anyimage.runtime
        target = runtime.root() / ".anyimage"
        target.mkdir()
        (target / "environment.json").write_text('{"python":"3.12"}')
        self.ai.addon_preferences().storage_root = str(target)
        operator = self.ai_setup.SetupAIServer()
        operator.location = str(target)
        operator.layout = Mock()
        with (
            patch.object(self.ai_setup, "ENVIRONMENT_DOWNLOAD_MB", 130),
            patch.object(self.runtime, "model_files_installed", return_value=True),
            patch.object(runtime, "_ensure_timer"),
            patch.object(runtime, "submit") as submit,
        ):
            operator.draw(None)
            self.assertEqual([call.kwargs["text"] for call in operator.layout.label.call_args_list],
                             [str(target), "Set up environment (about 130 MB to download, 4 min)"])
            operator.layout.prop.assert_any_call(self.ai.addon_preferences(), "use_mirror")
            operation = self.anyimage.setup_ai_server()
            operation.state = "succeeded"
            runtime._finish_operation(operation)
            submit.assert_not_called()

    def test_default_models_use_validation_errors_only_for_the_active_directory(self):
        runtime = self.anyimage.runtime
        with (
            patch.object(self.runtime, "model_files_installed", return_value=True),
            patch.object(runtime, "resource", return_value={"validation_errors": {"BIREFNET_LITE": "invalid"}}),
        ):
            self.assertEqual(self.runtime.missing_default_models(runtime.root()), ("BIREFNET_LITE",))
            self.assertEqual(self.runtime.missing_default_models(runtime.root() / "other"), ())

    def test_ai_status_reports_environment_and_individual_models(self):
        for state in ("IDLE", "UNAVAILABLE"):
            with (
                self.subTest(state=state),
                patch.object(self.anyimage.runtime, "state", return_value=state),
                patch.object(self.runtime, "model_files_installed", side_effect=lambda _, model: model.key != "BIREFNET_LITE"),
            ):
                status = self.runtime.ai_status()
                self.assertEqual(set(status), {"environment_ready", "models"})
                self.assertEqual(status["environment_ready"], state == "IDLE")
                self.assertFalse(status["models"]["BIREFNET_LITE"]["installed"])
                self.assertTrue(status["models"]["BEN3"]["installed"])

    def test_setup_uses_shared_mirror_preference_without_changing_storage(self):
        with tempfile.TemporaryDirectory() as directory:
            operator = self.ai_setup.SetupAIServer()
            operator.location = directory
            operator.layout = Mock()
            preferences = self.ai.addon_preferences()
            preferences.storage_root = str(Path(directory) / "current")
            preferences.use_mirror = True
            original = self.anyimage.preferences.server_location()
            operator.draw(self.fake_bpy.context)
            owner, name = operator.layout.prop.call_args.args
            self.assertIs(owner, preferences)
            self.assertEqual(name, "use_mirror")
            with patch.object(self.anyimage.runtime, "setup") as setup:
                for selected in (True, False):
                    owner.use_mirror = selected
                    self.assertEqual(operator.execute(None), {"FINISHED"})
                    setup.assert_called_with(target=Path(directory).resolve() / ".anyimage",
                                             mirror=selected, on_done=None)
            self.assertEqual(self.anyimage.preferences.server_location(), original)

    def test_api_download_job_returns_model_key(self):
        def download(name, parameters):
            yield 0.5, name
            self.assertEqual(name, "download_model")
            self.assertEqual(parameters, {"model": "BIREFNET_LITE", "use_mirror": False})

        completed = []
        with (
            patch.object(self.anyimage.runtime, "is_ready", return_value=True),
            patch.object(self.anyimage.runtime, "call", download),
            patch.object(self.anyimage.runtime, "_ensure_timer"),
            patch.object(self.fake_bpy.app, "background", True),
        ):
            job = self.anyimage.download_model("BIREFNET_LITE", on_done=completed.append)
            self.assertEqual(job.wait(), "BIREFNET_LITE")
            self.assertEqual(completed, [job])

    def test_api_offline_never_dispatches_or_opens_ui(self):
        with (
            patch.object(self.fake_bpy.app, "online_access", False),
            patch.object(self.anyimage.runtime, "call") as call,
            patch.object(self.anyimage.runtime, "setup") as setup,
        ):
            with self.assertRaisesRegex(RuntimeError, "Allow Online Access"):
                self.anyimage.setup_ai_server()
            job = self.anyimage.download_model("BIREFNET_LITE")
            self.assertEqual(job.state, "failed")
            self.assertIn("Allow Online Access", job.error)
            call.assert_not_called()
            setup.assert_not_called()

    def test_api_unloads_only_when_idle(self):
        done = Mock()
        with (
            patch.object(self.anyimage.runtime, "state", return_value="PROCESSING") as state,
            patch.object(self.anyimage.runtime, "clear_resource") as clear,
        ):
            with self.assertRaisesRegex(RuntimeError, "idle"):
                self.anyimage.unload_models()
            clear.assert_not_called()
            state.return_value = "IDLE"
            self.assertIs(self.anyimage.unload_models(on_done=done), clear.return_value)
            clear.assert_called_once_with("model_manager", on_done=done)


    def test_ai_environment_ui_types_are_registered(self):
        self.assertIn(self.ai_setup.SetupAIServer, self.anyimage.CLASSES)
        self.assertIn(
            self.ai_setup.OpenAIEnvironmentSettings,
            self.anyimage.CLASSES,
        )

    def test_installation_stops_if_online_access_is_revoked(self):
        with (
            patch.object(self.anyimage.runtime, "is_ready", return_value=True),
            patch.object(self.anyimage.runtime, "submit") as submit,
        ):
            self.anyimage.runtime.post_setup(self.anyimage.runtime)
            downloads = submit.call_args.args[0]
            self.assertEqual(next(downloads).name, "download_model")
            with patch.object(self.fake_bpy.app, "online_access", False):
                with self.assertRaisesRegex(RuntimeError, "Allow Online Access"):
                    next(downloads)

    def test_offline_manual_download_cancels_before_starting_a_job(self):
        context = self.fake_bpy.context
        with (
            patch.object(self.fake_bpy.app, "online_access", False),
            patch.object(context.window_manager, "popup_menu", create=True) as popup,
        ):
            single = self.ai_setup.DownloadModel()
            single.model = "BIREFNET_LITE"
            single.report = Mock()
            with patch.object(single, "execute") as execute:
                self.assertEqual(single.invoke(context, None), {"CANCELLED"})
                execute.assert_not_called()
            self.assertEqual(single.execute(context), {"CANCELLED"})
            single.report.assert_called_once_with({"ERROR"}, self.ai_setup.ONLINE_ACCESS_HINT)
            popup.assert_called_once()
            menu = Mock()
            popup.call_args.args[0](menu, context)
            menu.layout.label.assert_called_once_with(text=self.ai_setup.ONLINE_ACCESS_HINT, icon="ERROR")

    def test_download_button_follows_runtime_availability(self):
        for state, enabled in (("OFFLINE", True), ("PROCESSING", True), ("STOPPING", False), ("INSTALLING", False)):
            with self.subTest(state=state), patch.object(self.anyimage.runtime, "state", return_value=state):
                self.assertEqual(self.ai_setup.DownloadModel.poll(None), enabled)

    def test_manual_download_outlives_the_preferences_operator(self):
        runtime = self.anyimage.runtime
        self.ai.addon_preferences().use_mirror = True
        operator = self.ai_setup.DownloadModel()
        operator.model = "BIREFNET_LITE"
        reference = weakref.ref(operator)
        with (
            patch.object(runtime, "is_ready", return_value=True),
            patch.object(runtime, "call", return_value=iter([None])) as call,
        ):
            self.assertEqual(operator.invoke(self.fake_bpy.context, None), {"FINISHED"})
            del operator
            self.assertIsNone(reference())
            job, = runtime.jobs
            call.assert_called_once_with("download_model", {"model": "BIREFNET_LITE", "use_mirror": True})
            runtime._tick()
            self.assertEqual(job.state, "succeeded")
            self.assertEqual(job.result, "BIREFNET_LITE")

    def test_background_download_waits_for_completion(self):
        operator = self.ai_setup.DownloadModel()
        operator.model = "BIREFNET_LITE"
        with (
            patch.object(self.fake_bpy.app, "background", True),
            patch.object(self.anyimage.runtime, "is_ready", return_value=True),
            patch.object(self.anyimage.runtime, "call", return_value=iter([None])),
        ):
            self.assertEqual(operator.execute(self.fake_bpy.context), {"FINISHED"})
            self.assertFalse(self.anyimage.runtime.jobs)

    def test_unload_models_is_only_available_while_server_is_ready(self):
        for state, expected in (
            ("IDLE", True),
            ("PROCESSING", False),
            ("OFFLINE", False),
        ):
            with (
                self.subTest(state=state),
                patch.object(
                    self.anyimage.runtime,
                    "state",
                    return_value=state,
                ),
            ):
                self.assertEqual(self.ai_setup.UnloadModels.poll(None), expected)


    def test_ui_reads_model_files_without_starting_server(self):
        from dataclasses import replace

        catalog = self.runtime.model_catalog
        spec = replace(catalog.BEN3, files=(("ben3.onnx", 1, "unused"),))
        path = self.anyimage.runtime.root() / "models" / spec.directory_name / "ben3.onnx"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"a")
        with (
            patch.dict(catalog.DOWNLOADABLE_MODELS, {spec.key: spec}),
            patch.object(self.anyimage.runtime.server.control, "send", side_effect=AssertionError("UI contacted server")),
        ):
            self.assertTrue(self.runtime.ai_status()["models"][spec.key]["installed"])
            self.ai.require_model(spec.key)
            path.write_bytes(b"")
            self.assertFalse(self.runtime.ai_status()["models"][spec.key]["installed"])
            with self.assertRaisesRegex(RuntimeError, "Preferences > Add-ons > Any Image > AI"):
                self.ai.require_model(spec.key)

    def test_missing_environment_opens_setup(self):
        ops = Mock()
        with (
            patch.object(self.ai.bpy, "ops", SimpleNamespace(anyimage=ops), create=True),
            patch.object(self.anyimage.runtime, "is_ready", return_value=False),
        ):
            self.ai.invoke_ai_setup_if_needed(Mock(), "MOGE3_VITL")
            ops.setup_ai_server.assert_called_once_with("INVOKE_DEFAULT")

    def test_missing_model_warns_without_starting_download(self):
        ops = Mock()
        with (
            patch.object(self.ai.bpy, "ops", ops, create=True),
            patch.object(self.ai, "editable_image", return_value=SimpleNamespace(source="FILE")),
            patch.object(self.anyimage.runtime, "is_ready", return_value=True),
            patch.object(self.anyimage.runtime, "submit") as submit,
        ):
            for key in ("BIREFNET_LITE", "BEN3"):
                self.ai.addon_preferences().background_model = key
                operator = self.anyimage.RemoveBg()
                operator.report = Mock()
                operator.execute = Mock()
                self.assertEqual(operator.invoke(self.fake_bpy.context, None), {"CANCELLED"})
                operator.report.assert_called_once_with(
                    {"WARNING"}, "Download the selected model in Preferences > Add-ons > Any Image > AI."
                )
                operator.execute.assert_not_called()
            self.assertFalse(ops.mock_calls)
            submit.assert_not_called()

    def test_cutout_without_models_links_to_preferences(self):
        layout = Mock()
        settings = SimpleNamespace(cutout_model="NONE")
        context = SimpleNamespace(scene=SimpleNamespace(anyimage_settings=settings))
        with patch.object(self.anyimage.runtime, "is_ready", return_value=True):
            self.anyimage.CutoutTool.draw_settings(context, layout, None)
        layout.operator.assert_called_once_with("anyimage.open_ai_environment_settings", icon="PREFERENCES")
        self.assertFalse(layout.row.return_value.enabled)

    def test_feature_checks_only_the_selected_model(self):
        model = "MOGE3_VITL"
        self.ai.addon_preferences().geometry_model = model
        ops = Mock()
        installed = {model}
        errors = {}
        with (
            patch.object(self.ai.bpy, "ops", SimpleNamespace(anyimage=ops), create=True),
            patch.object(self.anyimage.runtime, "is_ready", return_value=True),
            patch.object(self.anyimage.runtime, "resource", return_value={"validation_errors": errors}),
            patch.object(self.runtime, "model_files_installed", side_effect=lambda _, spec: spec.key in installed),
        ):
            self.assertTrue(self.ai.model_ready(model))
            self.assertIsNone(self.ai.invoke_ai_setup_if_needed(Mock(), model))
            self.assertEqual(self.ai.geometry_job_parameters(None)["model"], model)
            self.assertFalse(ops.mock_calls)

            errors[model] = "invalid"
            self.assertFalse(self.ai.model_ready(model))
            owner = Mock()
            self.assertEqual(self.ai.invoke_ai_setup_if_needed(owner, model), {"CANCELLED"})
            self.assertIn("Preferences", owner.report.call_args.args[1])
            self.assertFalse(ops.mock_calls)
            with self.assertRaisesRegex(RuntimeError, "Download"):
                self.ai.geometry_job_parameters(None)
