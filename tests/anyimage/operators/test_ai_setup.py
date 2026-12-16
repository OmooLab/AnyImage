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
        operator.report = Mock()
        with patch.object(self.ai_setup, "inspect_installation", return_value={"environment_ready": True, "missing_models": ()}) as inspect:
            self.assertTrue(operator.check(None))
            operator.location = str(root / "second")
            inspect.side_effect = ValueError("Invalid location")
            with self.assertRaisesRegex(ValueError, "Invalid location"):
                operator.setup_parameters()
            inspect.assert_called_with(root / "second/.anyimage")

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
            parameters = operator.setup_parameters()
            with self.assertRaisesRegex(ValueError, "not a BlendJob installation"):
                self.anyimage.runtime.setup(**parameters)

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

                def submit(name, parameters):
                    self.assertEqual(name, "download_required_models")
                    server.download_required_models(context, parameters)

                owner = SimpleNamespace(submit=submit)
                with (
                    patch.dict(model_catalog.DOWNLOADABLE_MODELS, specs),
                    patch("server.model_manager.download_model") as download,
                ):
                    self.runtime.prepare_models(owner)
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
            parameters = operator.setup_parameters()
            self.assertEqual(Path(parameters["target"]), Path(directory).resolve() / ".anyimage")
            self.assertTrue(parameters["mirror"])
            self.assertTrue(parameters["online"])
            self.assertEqual(self.anyimage.preferences.server_location(), original)


    def test_ai_environment_ui_types_are_registered(self):
        self.assertIn(self.ai_setup.SetupAIServer, self.anyimage.CLASSES)
        self.assertIn(
            self.ai_setup.OpenAIEnvironmentSettings,
            self.anyimage.CLASSES,
        )

    def test_post_setup_passes_online_access_to_server_without_popup(self):
        owner = Mock()
        with (
            patch.object(self.fake_bpy.app, "online_access", False),
            patch.object(self.fake_bpy.context.window_manager, "popup_menu", create=True) as popup,
        ):
            self.runtime.prepare_models(owner)
        owner.submit.assert_called_once_with("download_required_models", {"online": False})
        popup.assert_not_called()

    def test_offline_manual_downloads_only_show_online_access_hint(self):
        context = self.fake_bpy.context
        with (
            patch.object(self.fake_bpy.app, "online_access", False),
            patch.object(context.window_manager, "popup_menu", create=True) as popup,
        ):
            for operator in (self.ai_setup.DownloadModel, self.ai_setup.DownloadRequiredModels):
                with self.subTest(operator=operator):
                    popup.reset_mock()
                    self.assertEqual(list(operator().run(context)), [])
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
        owner = SimpleNamespace(submit=Mock(side_effect=RuntimeError("Unable to start")))
        with self.assertRaisesRegex(RuntimeError, "Unable to start"):
            self.runtime.prepare_models(owner)
        self.assertEqual(owner.submit.call_args.args[0], "download_required_models")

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
        for environment_ready, expected in (
            (False, "setup_ai_server"), (True, "download_required_models"),
        ):
            with self.subTest(environment_ready=environment_ready):
                owner = SimpleNamespace(report=Mock())
                setup = Mock(return_value={"FINISHED"})
                download = Mock(return_value={"FINISHED"})
                with (
                    patch.object(self.ai, "ai_status", return_value={
                        "ready": False, "environment_ready": environment_ready,
                    }),
                    patch.object(self.ai.bpy, "ops", SimpleNamespace(anyimage=SimpleNamespace(
                        setup_ai_server=setup, download_required_models=download,
                    )), create=True),
                ):
                    self.assertEqual(self.ai.invoke_ai_setup_if_needed(owner), {"FINISHED"})
                chosen, other = (download, setup) if environment_ready else (setup, download)
                chosen.assert_called_once_with("INVOKE_DEFAULT")
                other.assert_not_called()
