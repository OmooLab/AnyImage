from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from tests.support.blender import BlenderTestCase


class PlaneOperatorsTest(BlenderTestCase):
    def test_plane_rejects_missing_animated_media(self):
        for kind in ("MOVIE", "SEQUENCE"):
            for duration in (1, 24):
                source = SimpleNamespace(data=SimpleNamespace(source=kind, frame_duration=duration))
                operator = SimpleNamespace(report=Mock())
                with patch.object(self.convert_to_plane.bpy.data, "is_saved", True, create=True):
                    result = self.convert_to_plane.ConvertToPlane.execute(
                        operator, SimpleNamespace(object=source))
                self.assertEqual(result, {"CANCELLED"})
                operator.report.assert_called_once_with({"ERROR"}, "Animated image requires a readable external file")

    def test_depth_plane_requests_ai_setup_for_movie_and_still(self):
        module = self.depth_plane
        for kind in ("MOVIE", "FILE"):
            context = SimpleNamespace(object=SimpleNamespace(data=SimpleNamespace(source=kind)))
            with patch.object(module, "invoke_ai_setup_if_needed", return_value={"FINISHED"}) as setup:
                operator = Mock()
                self.assertEqual(module.ConvertToDepthPlane.execute(operator, context), {"FINISHED"})
                setup.assert_called_once_with(operator)

    def test_depth_plane_results(self):
        module = self.depth_plane
        source = SimpleNamespace(data=SimpleNamespace(name="Source.png", source="FILE", is_dirty=False))
        context = SimpleNamespace(scene=object())
        result = SimpleNamespace(file=lambda key: Path("result") / key, value={"intrinsics": Mock()})
        for kind, space, failed in (("DEPTH", "OBJECT", False), ("RELIEF", "TANGENT", False), ("DEPTH", "OBJECT", True)):
            operator = SimpleNamespace(plane_type=kind, bl_label=kind, ready_message="Ready",
                                       _color_path=Mock(), _color_format=Mock())
            color, depth, normal, material = (Mock(users=0) for _ in range(4))
            with (
                self.subTest(kind=kind, failed=failed),
                patch.object(module, "conversion_source", return_value=source),
                patch.object(module, "load_material_color", return_value=color),
                patch.object(module, "load_geometry_image", side_effect=[depth, normal]) as load,
                patch.object(module, "create_image_material", return_value=material) as create,
                patch.object(module, "create_depth_plane_object") as place,
                patch.object(module, "push_edit_undo") as undo,
                patch.object(module.bpy, "data") as data,
            ):
                if failed:
                    place.side_effect = RuntimeError("failed")
                    with self.assertRaisesRegex(RuntimeError, "failed"):
                        module.DepthPlaneJob.response(operator, context, result)
                    data.materials.remove.assert_called_once_with(material, do_unlink=True)
                    self.assertEqual(data.images.remove.call_args_list,
                                     [call(image, do_unlink=True) for image in (depth, normal, color)])
                    undo.assert_not_called()
                else:
                    self.assertEqual(module.DepthPlaneJob.response(operator, context, result), "Ready")
                    undo.assert_called_once_with(kind)
                load.assert_called_with(Path("result") / f"{space.lower()}_normal", "Source_normal.png")
                create.assert_called_once_with(color, material_name="Source", normal_image=normal, normal_space=space)
