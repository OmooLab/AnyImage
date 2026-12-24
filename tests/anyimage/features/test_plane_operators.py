from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from tests.support.blender import BlenderTestCase


class PlaneOperatorsTest(BlenderTestCase):
    def test_plane_rejects_missing_animated_media(self):
        self.fake_bpy.data.is_saved = True
        for kind, message in (("MOVIE", "Right-click > Extract Frames first."),
                              ("SEQUENCE", "Animated image requires a readable external file")):
            for duration in (1, 24):
                source = SimpleNamespace(type="EMPTY", empty_display_type="IMAGE",
                                         data=SimpleNamespace(source=kind, frame_duration=duration))
                operator = self.to_plane.ToPlane()
                operator.bind(SimpleNamespace(object=source, view_layer=Mock(), scene=Mock(), area=None))
                with patch.object(self.to_plane, "validate_conversion"), self.assertRaisesRegex(ValueError, message):
                    next(operator.run())

    def test_depth_plane_requests_ai_setup_for_movie_and_still(self):
        module = self.to_depth_plane
        for kind in ("MOVIE", "FILE"):
            context = SimpleNamespace(object=SimpleNamespace(data=SimpleNamespace(source=kind)))
            with patch.object(module, "invoke_ai_setup_if_needed", return_value={"FINISHED"}) as setup:
                operator = Mock()
                self.assertEqual(module.ToDepthPlane.invoke(operator, context, None), {"FINISHED"})
                operator.execute.assert_not_called()
                setup.assert_called_once_with(operator, "MOGE2_VITS_NORMAL")

    def test_depth_plane_results(self):
        module = self.to_depth_plane
        source = SimpleNamespace(data=SimpleNamespace(name="Source.png", source="FILE", is_dirty=False))
        self.fake_bpy.context.view_layer = Mock()
        view_layer = Mock()
        result = SimpleNamespace(file=lambda key: Path("result") / key, value={"intrinsics": Mock()})
        for kind, space, failed in (("DEPTH", "OBJECT", False), ("RELIEF", "TANGENT", False), ("DEPTH", "OBJECT", True)):
            operator = module.ToDepthPlane if kind == "DEPTH" else module.ToReliefPlane
            color, depth, normal, material = (Mock(users=0) for _ in range(4))
            with (
                self.subTest(kind=kind, failed=failed),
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
                        module.create_plane(view_layer, source, result, Mock(), Mock(), kind)
                    data.materials.remove.assert_called_once_with(material, do_unlink=True)
                    self.assertEqual(data.images.remove.call_args_list,
                                     [call(image, do_unlink=True) for image in (depth, normal, color)])
                    undo.assert_not_called()
                else:
                    self.assertIs(module.create_plane(view_layer, source, result, Mock(), Mock(), kind), place.return_value)
                    undo.assert_called_once_with(operator.bl_label)
                load.assert_called_with(Path("result") / f"{space.lower()}_normal", "Source_normal.png")
                create.assert_called_once_with(color, material_name="Source", normal_image=normal, normal_space=space)
