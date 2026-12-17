import tempfile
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
        operator.use_mirror = False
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
        status = {"environment_ready": True, "missing_models": ("BIREFNET_LITE",)}
        with (
            patch.object(self.ai_setup, "inspect_installation", return_value=status) as inspect,
            patch.object(self.ai_setup, "ai_status", side_effect=AssertionError("Preview must use static labels")),
        ):
            operator.draw(None)
            operator.draw(None)
            inspect.assert_called_once_with(root / "first/.anyimage")
            operator.location = str(root / "second/.anyimage")
            operator.draw(None)
            self.assertEqual(inspect.call_count, 2)
            inspect.assert_called_with(root / "second/.anyimage")

    def test_setup_rechecks_directory_after_preview(self):
        with tempfile.TemporaryDirectory() as directory:
            operator = self.ai_setup.SetupAIServer()
            operator.layout = Mock()
            operator.location = directory
            operator.use_mirror = False
            operator.draw(None)
            target = Path(directory) / ".anyimage"
            target.mkdir()
            (target / "unrelated.txt").write_text("unrelated", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "not a BlendJob installation"):
                self.anyimage.setup_ai_server(directory)

    def test_post_setup_downloads_only_missing_or_corrupt_models(self):
        import hashlib
        from dataclasses import replace
        import server
        from server import model_catalog
        from server.model_manager import ModelManager

        content = b"verified"
        specs = {
            key: replace(
                model_catalog.get_downloadable_model(key),
                files=(("model.onnx", len(content), hashlib.sha256(content).hexdigest()),),
            )
            for key in model_catalog.DEFAULT_MODEL_KEYS
        }
        for state in ("ready", "missing", "corrupt"):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as directory:
                manager = ModelManager(directory)
                for spec in specs.values():
                    path = manager.directory(spec.key) / "model.onnx"
                    path.parent.mkdir(parents=True)
                    path.write_bytes(content)
                affected = model_catalog.DEFAULT_MODEL_KEYS[0]
                path = manager.directory(affected) / "model.onnx"
                if state == "missing":
                    path.unlink()
                elif state == "corrupt":
                    path.write_bytes(b"damaged!")
                context = SimpleNamespace(resource=lambda _: manager, progress=Mock(), check_cancelled=Mock())

                with (
                    patch.dict(model_catalog.DOWNLOADABLE_MODELS, specs),
                    patch("server.model_manager.download_model") as download,
                    patch.object(self.anyimage.runtime, "submit") as submit,
                ):
                    self.runtime.prepare_models(self.anyimage.runtime)
                    request = next(submit.call_args.args[0])
                    self.assertEqual(request.name, "download_required_models")
                    server.download_required_models(context, request.parameters)
                self.assertEqual(
                    [call.args[0].key for call in download.call_args_list],
                    [] if state == "ready" else [affected],
                )

    def test_required_model_operator_requests_all_default_models(self):
        operator = self.ai_setup.DownloadRequiredModels()
        with patch.object(self.ai_setup, "require_environment"):
            parameters = next(operator.run(None)).parameters

        import server

        manager = Mock()
        context = SimpleNamespace(resource=lambda _: manager)
        server.download_required_models(context, parameters)
        manager.download_missing.assert_called_once_with(
            context, ("MOGE2_VITS_NORMAL", "BIREFNET_LITE", "REALESRGAN_GENERAL_WDN_X4V3"), online=True,
        )

    def test_ai_status_checks_environment_and_required_model_files(self):
        for state in ("IDLE", "UNAVAILABLE"):
            with (
                self.subTest(state=state),
                patch.object(self.anyimage.runtime, "state", return_value=state),
                patch.object(self.runtime, "model_files_installed", side_effect=lambda _, model: model.key != "BIREFNET_LITE"),
            ):
                status = self.runtime.ai_status()
                self.assertEqual(status["environment_ready"], state == "IDLE")
                self.assertEqual(status["missing_models"], ("BIREFNET_LITE",))
                self.assertFalse(status["ready"])

    def test_setup_prepares_the_selected_location_without_changing_preferences(self):
        with tempfile.TemporaryDirectory() as directory:
            operator = self.ai_setup.SetupAIServer()
            operator.location = directory
            operator.use_mirror = True
            self.fake_bpy.context.preferences.addons["anyimage"].preferences.storage_root = str(Path(directory) / "current")
            original = self.anyimage.preferences.server_location()
            with patch.object(self.anyimage.runtime, "setup") as setup:
                self.assertEqual(operator.execute(None), {"FINISHED"})
                setup.assert_called_once_with(target=str(Path(directory).resolve() / ".anyimage"),
                                              mirror=True, online=True, on_done=None)
            self.assertEqual(self.anyimage.preferences.server_location(), original)

    def test_api_download_jobs_return_model_keys(self):
        def download(name, parameters):
            yield 0.5, name
            if name == "download_model":
                self.assertEqual(parameters, {"model": "BIREFNET_LITE"})
            else:
                self.assertEqual(name, "download_required_models")
                self.assertEqual(parameters, {"online": True})
            return SimpleNamespace(value={"downloaded": ["BIREFNET_LITE"]})

        completed = []
        with (
            patch.object(self.ai_setup, "require_environment"),
            patch.object(self.anyimage.runtime, "call", download),
            patch.object(self.anyimage.runtime, "_ensure_timer"),
            patch.object(self.fake_bpy.app, "background", True),
        ):
            job = self.anyimage.download_model("BIREFNET_LITE", on_done=completed.append)
            self.assertEqual(job.wait(), "BIREFNET_LITE")
            self.assertEqual(completed, [job])
            self.assertEqual(self.anyimage.download_required_models().wait(), ["BIREFNET_LITE"])

    def test_api_offline_never_dispatches_or_opens_ui(self):
        with (
            patch.object(self.fake_bpy.app, "online_access", False),
            patch.object(self.anyimage.runtime, "call") as call,
            patch.object(self.anyimage.runtime, "setup") as setup,
        ):
            with self.assertRaisesRegex(RuntimeError, "Allow Online Access"):
                self.anyimage.setup_ai_server()
            for job in (self.anyimage.download_model("BIREFNET_LITE"), self.anyimage.download_required_models()):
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

    def test_post_setup_passes_online_access_to_server_without_popup(self):
        with (
            patch.object(self.fake_bpy.app, "online_access", False),
            patch.object(self.fake_bpy.context.window_manager, "popup_menu", create=True) as popup,
            patch.object(self.anyimage.runtime, "submit") as submit,
        ):
            self.runtime.prepare_models(self.anyimage.runtime)
            request = next(submit.call_args.args[0])
        self.assertEqual(request.name, "download_required_models")
        self.assertEqual(request.parameters, {"online": False})
        popup.assert_not_called()

    def test_offline_manual_downloads_only_show_online_access_hint(self):
        context = self.fake_bpy.context
        with (
            patch.object(self.fake_bpy.app, "online_access", False),
            patch.object(context.window_manager, "popup_menu", create=True) as popup,
        ):
            single = self.ai_setup.DownloadModel()
            single.model = "BIREFNET_LITE"
            for operator in (single, self.ai_setup.DownloadRequiredModels()):
                with self.subTest(operator=operator):
                    popup.reset_mock()
                    self.assertEqual(list(operator.run(context)), [])
                    popup.assert_called_once()
                    menu = Mock()
                    popup.call_args.args[0](menu, context)
                    menu.layout.label.assert_called_once_with(text=self.ai_setup.ONLINE_ACCESS_HINT, icon="ERROR")

    def test_online_single_model_download_requests_selected_model(self):
        operator = self.ai_setup.DownloadModel()
        operator.model = "BIREFNET_LITE"
        with patch.object(self.ai_setup, "require_environment"):
            request = next(operator.run(self.fake_bpy.context))
        self.assertEqual(request.name, "download_model")
        self.assertEqual(request.parameters, {"model": operator.model})

    def test_post_setup_reports_download_dispatch_failure(self):
        with (
            patch.object(self.anyimage.runtime, "submit", side_effect=RuntimeError("Unable to start")),
            self.assertRaisesRegex(RuntimeError, "Unable to start"),
        ):
            self.runtime.prepare_models(self.anyimage.runtime)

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


    def test_ui_reads_required_model_files_without_starting_server(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            from dataclasses import replace

            catalog = self.runtime.model_catalog
            specs = {
                key: replace(catalog.get_downloadable_model(key), files=tuple(
                    (name, 1, "unused") for name, _, _ in catalog.get_downloadable_model(key).files
                ))
                for key in catalog.DEFAULT_MODEL_KEYS
            }
            for spec in specs.values():
                for name, _, _ in spec.files:
                    path = root / "models" / spec.directory_name / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(b"a")

            with (
                patch.dict(catalog.DOWNLOADABLE_MODELS, specs),
                patch.object(
                    self.anyimage.runtime,
                    "root",
                    return_value=root,
                ),
                patch.object(
                    self.anyimage.runtime.server.control,
                    "send",
                    side_effect=AssertionError("UI must not send Server commands"),
                ),
            ):
                self.assertEqual(self.runtime.ai_status()["missing_models"], ())
                self.ai.require_model(spec.key)
                path.write_bytes(b"")
                self.assertIn(spec.key, self.runtime.ai_status()["missing_models"])
                with self.assertRaisesRegex(RuntimeError, spec.label):
                    self.ai.require_model(spec.key)

    def test_setup_dispatches_environment_or_required_models(self):
        ops = Mock()
        owner = Mock()
        with (
            patch.object(self.ai.bpy, "ops", SimpleNamespace(anyimage=ops), create=True),
            patch.object(self.anyimage.runtime, "is_ready", side_effect=(False, True)),
            patch.object(self.runtime, "model_files_installed", return_value=False),
        ):
            self.ai.invoke_ai_setup_if_needed(owner, "geometry_model")
            ops.setup_ai_server.assert_called_once_with("INVOKE_DEFAULT")
            self.ai.invoke_ai_setup_if_needed(owner, "background_model")
            ops.download_required_models.assert_called_once_with("INVOKE_DEFAULT")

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
            self.assertFalse(self.runtime.ai_status()["ready"])
            self.assertTrue(self.ai.model_ready("geometry_model"))
            self.assertIsNone(self.ai.invoke_ai_setup_if_needed(Mock(), "geometry_model"))
            self.assertEqual(self.ai.geometry_job_parameters(None)["model"], model)
            self.assertFalse(ops.mock_calls)

            installed.update(self.runtime.model_catalog.DEFAULT_MODEL_KEYS)
            errors[model] = "invalid"
            self.assertTrue(self.runtime.ai_status()["ready"])
            self.assertFalse(self.ai.model_ready("geometry_model"))
            layout = Mock()
            self.assertFalse(self.ai_setup.draw_ai_setup(layout, model=model))
            self.assertEqual(layout.operator.return_value.model, model)
            self.ai.invoke_ai_setup_if_needed(Mock(), "geometry_model")
            ops.download_model.assert_called_once_with("INVOKE_DEFAULT", model=model)
            with self.assertRaisesRegex(RuntimeError, "Download"):
                self.ai.geometry_job_parameters(None)
