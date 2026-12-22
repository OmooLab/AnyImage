import importlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from tests.support.blender import BlenderTestCase


class CutoutOperatorsTest(BlenderTestCase):
    def test_cutout_gestures_use_click_or_drag_and_lasso_finishes_on_release(self):
        from mathutils import Matrix

        image_gesture = importlib.import_module("anyimage.common.image_gesture")
        source = SimpleNamespace(name="Source", matrix_world=Matrix.Identity(4), data=object())
        context = SimpleNamespace(
            area=SimpleNamespace(as_pointer=lambda: 1, tag_redraw=Mock()),
            region=SimpleNamespace(as_pointer=lambda: 2, x=100, y=50),
            workspace=SimpleNamespace(status_text_set=Mock()),
            window_manager=SimpleNamespace(modal_handler_add=Mock()),
            scene=SimpleNamespace(anyimage_settings=SimpleNamespace(mask_gesture="BRUSH")),
        )
        event = SimpleNamespace(type="LEFTMOUSE", value="PRESS", mouse_region_x=12, mouse_region_y=18, mouse_prev_press_x=96, mouse_prev_press_y=69)
        with (
            patch.object(image_gesture, "clicked_image_source", return_value=source),
            patch.object(image_gesture, "active_image_edit_source", return_value=source),
            patch.object(self.fake_bpy.types, "SpaceView3D", SimpleNamespace(draw_handler_add=Mock()), create=True),
        ):
            for gesture in ("LASSO", "POLYLINE"):
                with self.subTest(gesture=gesture):
                    context.scene.anyimage_settings.cutout_gesture = gesture
                    operator = self.cutout_operators.CutoutGesture()
                    operator.report = Mock()
                    event.value = "PRESS" if gesture == "LASSO" else "CLICK_DRAG"
                    self.assertEqual(operator.invoke(context, event), {"PASS_THROUGH"})
                    event.value = "CLICK_DRAG" if gesture == "LASSO" else "PRESS"
                    self.assertEqual(operator.invoke(context, event), {"RUNNING_MODAL"})
                    self.assertEqual(operator._path, [(-4, 19)] if gesture == "LASSO" else [(12, 18)])
                    self.assertEqual(operator.gesture, gesture)
                    self.assertEqual(context.scene.anyimage_settings.mask_gesture, "BRUSH")
                    operator._complete = Mock(return_value={"FINISHED"})
                    release = SimpleNamespace(type="LEFTMOUSE", value="RELEASE", mouse_region_x=20, mouse_region_y=30)
                    result = operator.modal(context, release)
                    if gesture == "LASSO":
                        self.assertEqual(result, {"FINISHED"})
                        operator._complete.assert_called_once_with(context, release)
                    else:
                        operator._complete.assert_not_called()

    def test_flat_and_solid_without_ai_build_locally(self):
        import numpy as np

        source = SimpleNamespace(type="EMPTY", empty_display_type="IMAGE", matrix_world=Mock(),
                                 data=SimpleNamespace(size=(10, 10)), select_set=Mock(),
                                 empty_display_size=10, empty_image_offset=(-0.5, -0.5))
        collection = Mock()
        context = SimpleNamespace(scene=SimpleNamespace(collection=collection, frame_current=1),
                                  collection=collection, view_layer=Mock(), preferences=self.fake_bpy.context.preferences)
        selection = self.image_selection.SelectionMask(np.ones((8, 8)), (1, 1, 9, 9))
        module = self.cutout_operators
        for shape in ("FLAT", "SOLID"):
            shading = SimpleNamespace(type="WIREFRAME", use_scene_world=False)
            context.space_data = SimpleNamespace(type="VIEW_3D", shading=shading)
            operator = SimpleNamespace(source_object_name="Source", selection_path_json=json.dumps({"points": [[1, 1], [9, 1], [9, 9]]}), shape=shape, gesture="POLYLINE", edge_length=0.1, alpha_threshold=0.25, fine_outline=False, report=Mock())
            source.bounds = (-4, 4, -4, 4)
            source.image_name, source.image_format = "Color", Mock()
            source.rgba = np.ones((8, 8, 4))
            color = Mock(users=1)
            mesh = SimpleNamespace(mask="Mask")
            with (
                patch.object(self.fake_bpy, "context", context),
                patch.object(self.cutout_operators, "require_image_empty", return_value=source),
                patch.object(self.cutout_operators, "image_rgba", return_value=np.ones((10, 10, 4))),
                patch.object(self.cutout_geometry, "rasterize_selection_path", return_value=selection),
                patch.object(module.CutoutSource, "capture", return_value=source),
                patch.object(self.cutout_object, "create_crop_color_image", return_value=color),
                patch.object(self.cutout_object, "build_cutout_shape", return_value=mesh),
                patch.object(self.cutout_object, "pad_cutout_images") as pad,
                patch.object(self.cutout_object, "push_edit_undo") as undo,
                patch.object(self.cutout_object, "create_shape_object",
                             side_effect=lambda *args, **kw: self.assertEqual(shading.type, "MATERIAL")) as create,
            ):
                self.assertEqual(module.Cutout.execute(operator, context), {"FINISHED"})
            self.assertFalse(shading.use_scene_world)
            self.assertIs(create.call_args.args[0].collection, collection)
            self.assertEqual(create.call_args.args[1:], (source, shape, mesh))
            self.assertEqual(create.call_args.kwargs["color_image"], color)
            self.assertEqual(create.call_args.kwargs["mode"], "SHELL")
            self.assertEqual(pad.call_args.args[0].shape, (8, 8, 4))
            undo.assert_called_once_with(f"Convert to {shape.replace('_', ' ').title()}")

    def test_ai_cutout_writes_the_selection_bounds_image(self):
        import numpy as np

        source = SimpleNamespace(
            type="EMPTY", empty_display_type="IMAGE", data=SimpleNamespace(size=(8, 4)),
            select_set=lambda _value: None, matrix_world=Mock(),
        )
        collection = Mock()
        context = SimpleNamespace(scene=SimpleNamespace(collection=collection, frame_current=5),
                                  collection=collection, view_layer=Mock())
        source_rgba = np.ones((4, 8, 4), dtype=np.float32)
        source_rgba[1:3, 1:7, 3] = 0.5
        selection_mask = self.image_selection.SelectionMask(
            np.full((2, 6), 0.75, dtype=np.float32),
            (1, 1, 7, 3),
        )
        operator = self.cutout_main.CutoutAI()
        operator.alpha_threshold = 0.25
        operator.fine_outline = False
        operator.source_object_name = "Source"
        operator.selection_path_json = json.dumps(
            {"points": [[1, 1], [7, 1], [7, 3], [1, 3]]}
        )
        operator.shape = "DEPTH_SOLID"
        operator.model = "MOGE3_VITL"
        operator.gesture = "LASSO"
        operator.edge_length = 0.1
        operator.report = lambda *_args: None

        def predict(name, parameters):
            self.assertEqual(name, "generate_cutout_artifacts")
            yield 0.5, "Processing"
            return Mock(value={"intrinsics": "Camera"})

        with (
            patch.object(self.cutout_operators, "require_image_empty", return_value=source),
            patch.object(self.cutout_operators, "image_rgba", return_value=source_rgba) as read_rgba,
            patch.object(self.cutout_main.CutoutSource, "capture", return_value=Mock(collection=collection)),
            patch.object(self.cutout_geometry, "rasterize_selection_path", return_value=selection_mask) as rasterize,
            patch.object(self.cutout_main, "invoke_ai_setup_if_needed", return_value=None) as setup,
            patch.object(self.cutout_main, "prepare_ai_input", return_value=Path(__file__)) as prepare_input,
            patch.object(self.cutout_main, "geometry_job_parameters", return_value={}) as geometry,
            patch.object(self.cutout_main.runtime, "call", side_effect=predict) as request,
            patch.object(self.cutout_main, "load_geometry_image"),
            patch.object(self.cutout_main, "create_cutout_shape") as create_shape,
        ):
            self.assertEqual(operator.invoke(context, None), {"FINISHED"})
            setup.assert_called_once_with(operator, operator.model)
            geometry.assert_called_once_with(context, operator.model)
            parameters = request.call_args.args[1]
            selection = create_shape.call_args.args[4]
            self.assertEqual(create_shape.call_args.kwargs["mode"], "BALLOON")

        self.assertEqual(parameters["input"], str(Path(__file__)))
        self.assertTrue(parameters["generate_depth"])
        np.testing.assert_array_equal(selection.values, np.full((2, 6), 0.375))
        self.assertEqual(selection.bounds, selection_mask.bounds)
        read_rgba.assert_called_once_with(source.data)
        rasterize.assert_called_once()
        self.assertIs(prepare_input.call_args.args[0], source.data)
        np.testing.assert_array_equal(prepare_input.call_args.args[1], source_rgba)
        self.assertEqual(prepare_input.call_args.kwargs["bounds"], selection_mask.bounds)


    def test_transparent_cutout_stops_before_material_export_or_ai_setup(self):
        import numpy as np

        source = SimpleNamespace(type="EMPTY", empty_display_type="IMAGE",
                                 data=SimpleNamespace(size=(8, 8)), select_set=Mock())
        context = SimpleNamespace(scene=SimpleNamespace(frame_current=1))
        rgba = np.ones((8, 8, 4), dtype=np.float32)
        rgba[1:7, 1:7, 3] = 0
        for operator_type, shape in (
            (self.cutout_operators.Cutout, "FLAT"),
            (self.cutout_main.CutoutAI, "DEPTH_SOLID"),
        ):
            with self.subTest(shape=shape):
                operator = operator_type()
                operator.source_object_name = "Source"
                operator.selection_path_json = json.dumps({"points": [[2, 2], [6, 2], [6, 6], [2, 6]]})
                operator.shape = shape
                operator.alpha_threshold = 0.25
                operator.model = "MOGE2_VITS_NORMAL"
                operator.report = Mock()
                with (
                    patch.object(self.cutout_operators, "require_image_empty", return_value=source),
                    patch.object(self.cutout_operators, "image_rgba", return_value=rgba),
                    patch.object(self.cutout_main, "invoke_ai_setup_if_needed") as setup,
                    patch.object(self.cutout_object, "create_crop_color_image") as local_color,
                    patch.object(self.cutout_main, "prepare_ai_input") as ai_color,
                ):
                    result = operator.invoke(context, None) if shape == "DEPTH_SOLID" else operator.execute(context)
                    self.assertEqual(result, {"CANCELLED"})
                operator.report.assert_called_once_with({"WARNING"}, "The Cutout selection contains no visible image pixels")
                setup.assert_not_called()
                local_color.assert_not_called()
                ai_color.assert_not_called()


    def test_cutout_rejects_other_model_families_before_setup_or_inference(self):
        operator = self.cutout_main.CutoutAI()
        operator.model = "BIREFNET_LITE"
        operator.report = Mock()
        with (
            patch.object(self.cutout_main, "invoke_ai_setup_if_needed") as setup,
            patch.object(self.cutout_main.runtime, "call") as request,
        ):
            self.assertEqual(operator.invoke(None, None), {"CANCELLED"})
            operator.report.assert_called_once_with({"ERROR"}, "Unsupported Cutout model: BIREFNET_LITE")
            with self.assertRaisesRegex(ValueError, "Unsupported Cutout model"):
                operator.bind(None)
            setup.assert_not_called()
            request.assert_not_called()

    def test_cutout_request_only_adds_depth_for_depth_shapes(self):
        operator = self.cutout_main.CutoutAI()
        operator.model = "MOGE3_VITL"
        operator.gesture = "LASSO"
        operator.edge_length = 0.1
        operator.alpha_threshold = 0.25
        operator.fine_outline = False
        operator.report = Mock()
        with (
            patch.object(self.cutout_main.CutoutSource, "capture"),
            patch.object(self.cutout_main, "cutout_selection_path", return_value=(Mock(), Mock())),
            patch.object(self.cutout_main, "read_image_selection", return_value=(
                Mock(), SimpleNamespace(bounds=(1, 2, 5, 5)),
            )),
            patch.object(self.cutout_main, "prepare_ai_input", return_value=Path("input.npy")),
            patch.object(self.cutout_main, "geometry_job_parameters", return_value={"model": "MOGE3_VITL"}),
        ):
            for shape in ("FLAT", "SOLID", "DEPTH_SOLID", "DEPTH_SYMMETRY"):
                operator.shape = shape
                operator.bind(SimpleNamespace(scene=Mock(), collection=Mock(), view_layer=Mock()))
                self.assertEqual(next(operator.run()).parameters, {
                    "model": "MOGE3_VITL", "input": "input.npy", "output_size": (4, 3),
                    "generate_depth": shape in {"DEPTH_SOLID", "DEPTH_SYMMETRY"},
                })


    def test_cutout_tool_settings_gate_normal_generation(self):
        class Row:
            def __init__(self, events):
                self.events = events
                self.enabled = True

            def prop(self, _owner, name, **_options):
                self.events.append(("prop", name, self.enabled))

        class Layout:
            def __init__(self):
                self.events = []

            def operator(self, identifier, **_options):
                self.events.append(("operator", identifier, True))

            def row(self):
                return Row(self.events)

            def prop(self, _owner, name, **_options):
                self.events.append(("prop", name, True))

        settings = SimpleNamespace(cutout_model="NONE")
        context = SimpleNamespace(scene=SimpleNamespace(anyimage_settings=settings))
        setup = ("operator", "anyimage.setup_ai_server", True)
        with patch.object(self.anyimage.runtime, "is_ready", return_value=False):
            cutout_tool = importlib.import_module("anyimage.ai_ui").CutoutTool
            layout = Layout()
            cutout_tool.draw_settings(context, layout, None)
            self.assertEqual(
                layout.events,
                [
                    ("prop", "cutout_gesture", True),
                    ("prop", "cutout_edge_length", True),
                    ("prop", "cutout_fine_outline", True),
                    ("prop", "cutout_alpha_threshold", True),
                    setup,
                    ("prop", "cutout_generate_normal", False),
                ],
            )

        settings.cutout_model = "MOGE3_VITL"
        with (
            patch.object(self.anyimage.runtime, "is_ready", return_value=True),
            patch.object(self.runtime, "model_files_installed", side_effect=lambda _, model: model.key == "MOGE3_VITL"),
        ):
            layout = Layout()
            cutout_tool.draw_settings(context, layout, None)
        self.assertNotIn(setup, layout.events)
        self.assertIn(("prop", "cutout_model", True), layout.events)
        self.assertTrue(all(event[2] for event in layout.events))


    def test_cutout_ai_response_crops_validated_source_and_reuses_selection(self):
        import numpy as np
        from blendjob.result import JobResult

        content_values = np.ones((3, 4), dtype=np.float32)
        content_values[:, 0] = 0.0
        bounds = (10, 20, 14, 23)
        operator = self.cutout_main.CutoutAI()
        operator.alpha_threshold = 0.25
        operator.fine_outline = False
        operator.source_object_name = "Source"
        operator.shape = "FLAT"
        operator.model = "MOGE2_VITS_NORMAL"
        operator.gesture = "POLYLINE"
        operator.report = Mock()
        operator.edge_length = 0.1
        selection = self.image_selection.SelectionMask(content_values, bounds)
        results = (
            JobResult("cutout", Path(__file__).parent, {}),
            JobResult("cutout", Path(__file__).parent, {"object_normal": "missing.png"}),
        )

        collection = Mock()
        source = SimpleNamespace(collection=collection, image_name="Source")
        with (
            patch.object(self.cutout_main, "cutout_selection_path", return_value=(Mock(), Mock())),
            patch.object(self.cutout_main, "read_image_selection", return_value=(Mock(), selection)),
            patch.object(self.cutout_main, "create_cutout_shape") as create_shape,
            patch.object(self.cutout_object, "configured_cutout_boundary_padding", return_value=3.5),
            patch.object(self.cutout_main, "geometry_job_parameters", return_value={}),
            patch.object(self.cutout_main, "prepare_ai_input", return_value=Path("input.npy")),
            patch.object(self.cutout_main.CutoutSource, "capture", return_value=source),
        ):
            for result in results:
                operator.bind(SimpleNamespace(scene=Mock(), collection=collection, view_layer=Mock()))
                steps = operator.run()
                self.assertEqual(next(steps).name, "generate_cutout_artifacts")
                with self.assertRaises(StopIteration) as done:
                    steps.send(result)
                self.assertEqual(done.exception.value, "Flat is ready")

        self.assertEqual(operator.report.call_count, 2)
        operator.report.assert_called_with(
            {"WARNING"}, "The normal texture is missing; the shape was created without it",
        )
        self.assertEqual(create_shape.call_args.kwargs["mode"], "SHELL")
        self.assertIs(create_shape.call_args.args[4], selection)
        self.assertIs(create_shape.call_args.args[1], source)
        self.assertEqual(create_shape.call_args.kwargs["alpha_threshold"], 0.25)
        self.assertIs(create_shape.call_args.kwargs["fine_outline"], False)
        self.assertEqual(create_shape.call_args.args[0].boundary_padding, 3.5)
