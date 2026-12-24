from types import SimpleNamespace
from unittest.mock import Mock, patch

from blendjob.jobs import Job

from tests.support.blender import BlenderTestCase


class ServerPanelTest(BlenderTestCase):

    def test_jobs_panel_lists_local_and_server_jobs_once_with_individual_cancel_buttons(self):
        runtime = self.anyimage.runtime
        local = Job(runtime, "match_color_sequence", {})
        remote = Job(runtime, "remove_bg", {}, _function="remove_bg")
        panel = self.anyimage.JobsPanel()
        panel.layout = Mock()
        panel.layout.row.return_value = panel.layout
        buttons = [SimpleNamespace(), SimpleNamespace()]
        panel.layout.operator.side_effect = buttons
        with patch.object(runtime, "jobs", [local, remote]):
            self._draw_server_panel("PROCESSING")
            panel.draw(None)
        self.assertEqual([button.job_id for button in buttons], [local.id, remote.id])

    def test_server_panel_shows_maintenance_without_model_controls(self):
        for state in ("INSTALLING", "MIGRATING"):
            events = self._draw_server_panel(state, cached_names=("BIREFNET_LITE",))
            self.assertEqual(events.operators, [
                (self.anyimage.OpenAIEnvironmentSettings.bl_idname, True),
                ("anyimage.open_server_log", True),
            ])
            self.assertNotIn("Models Loaded", events.sequence)

    def test_server_panel_shows_controls_for_every_running_state(self):
        for state, label, icon in (
            ("IDLE", "Idle", "RADIOBUT_ON"),
            ("PROCESSING", "Processing", "TIME"),
        ):
            with self.subTest(state=state):
                events = self._draw_server_panel(state)
                operators = [identifier for identifier, _enabled in events.operators]
                self.assertEqual(events.sequence[0], self.anyimage.OpenAIEnvironmentSettings.bl_idname)
                self.assertIn(("row", label, icon), events.labels)
                self.assertIn("anyimage.restart_server", operators)
                self.assertIn("anyimage.stop_server", operators)
                self.assertNotIn("Models Loaded", events.sequence)
                self.assertNotIn("anyimage.unload_models", operators)
                self.assertIn(("anyimage.open_server_log", True), events.operators)
                self.assertNotIn("anyimage.clear_job_files", operators)

        for state in ("OFFLINE", "STARTING", "STOPPING", "ERROR"):
            with self.subTest(state=state):
                events = self._draw_server_panel(state)
                operators = [identifier for identifier, _enabled in events.operators]
                if state != "ERROR":
                    self.assertNotIn("anyimage.restart_server", operators)
                if state != "STARTING" and state != "ERROR":
                    self.assertNotIn("anyimage.stop_server", operators)
                if state == "STOPPING":
                    self.assertNotIn("anyimage.start_server", operators)
                    self.assertIn(("row", "Stopping", "TIME"), events.labels)
                self.assertNotIn("Models Loaded", events.sequence)

    def test_server_panel_lists_only_loaded_models(self):
        empty = self._draw_server_panel("IDLE", cached_names=(None, None, None))
        self.assertNotIn("Models Loaded", empty.sequence)
        events = self._draw_server_panel("IDLE", cached_names=("MOGE2_VITS_NORMAL", None, None))
        self.assertLess(events.sequence.index("anyimage.open_server_log"), events.sequence.index("Models Loaded"))
        self.assertIn(("anyimage.unload_models", True), events.operators)
        self.assertIn(("row", "Depth & Normal Model  [ Fast ]", "RADIOBUT_ON"), events.labels)
        self.assertNotIn("Remove Background", events.sequence)
        self.assertNotIn("Upscale Image", events.sequence)

    def test_maintenance_controls_without_environment(self):
        self.assertEqual(self.anyimage.ServerPanel.bl_label, "Server")
        events = self._draw_server_panel("UNAVAILABLE")
        self.assertNotIn("anyimage.open_server_log", events.options)
        self.assertNotIn("anyimage.clear_job_files", events.options)
        settings = self.anyimage.OpenAIEnvironmentSettings.bl_idname
        self.assertEqual(events.sequence[:3], [settings, "Environment is not installed", "anyimage.setup_ai_server"])
        self.assertEqual(events.options[settings], {"icon": "PREFERENCES"})

    def test_danger_zone_is_last_collapsed_and_contains_only_cleanup(self):
        panel_type = self.anyimage.DangerZonePanel
        self.assertIn(panel_type, self.anyimage.CLASSES)
        self.assertEqual(panel_type.bl_options, {"DEFAULT_CLOSED"})
        self.assertGreater(panel_type.bl_order, self.anyimage.ServerPanel.bl_order)
        events = self._draw_server_panel("IDLE", panel_type=panel_type)
        cleanup = self.anyimage.CleanUnusedSequences.bl_idname
        self.assertEqual(events.operators, [("anyimage.clear_job_files", True), (cleanup, True)])
        self.assertEqual(events.parents["anyimage.clear_job_files"].operator_context, "INVOKE_DEFAULT")
        self.assertEqual(events.parents[cleanup].operator_context, "INVOKE_DEFAULT")

        lite = self.lite_addon.DangerZonePanelLite
        self.assertIn(lite, self.lite_addon.CLASSES)
        events = self._draw_server_panel("UNAVAILABLE", panel_type=lite)
        self.assertEqual(events.operators, [(cleanup, True)])
        self.assertEqual(events.parents[cleanup].operator_context, "INVOKE_DEFAULT")

    def _draw_server_panel(self, state, cached_names=(), panel_type=None):
        events = SimpleNamespace(labels=[], operators=[], options={}, sequence=[], parents={})

        class Layout:
            def __init__(self, kind="layout", parent=None):
                self.kind = kind
                self.parent = parent
                self._enabled = True

            @property
            def enabled(self):
                return self._enabled and (self.parent is None or self.parent.enabled)

            @enabled.setter
            def enabled(self, value):
                self._enabled = value

            def row(self, **_options):
                return Layout("row", self)

            def column(self, **_options):
                return Layout("column", self)

            def label(self, **options):
                events.sequence.append(options.get("text"))
                events.parents[options.get("text")] = self
                events.labels.append(
                    (self.kind, options.get("text"), options.get("icon"))
                )

            def operator(self, identifier, **_options):
                events.sequence.append(identifier)
                events.parents[identifier] = self
                events.operators.append((identifier, self.enabled))
                events.options[identifier] = _options
                return SimpleNamespace()

        panel = (panel_type or self.anyimage.ServerPanel)()
        panel.layout = Layout()
        loaded = dict(
            zip(("geometry", "background", "upscale"), cached_names)
        )
        runtime = self.anyimage.runtime
        with (
            patch.object(runtime, "state", return_value=state),
            patch.object(runtime, "resource", return_value={"loaded": loaded}),
        ):
            panel.draw(None)
        return events
