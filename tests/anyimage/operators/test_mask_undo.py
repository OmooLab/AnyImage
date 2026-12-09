from unittest.mock import patch
import bpy
import numpy as np
import pytest


from anyimage.common import image, image_gesture
from anyimage.operators import mask_tool as mask


@pytest.mark.parametrize("gesture,alpha_mode", [("LASSO", "STRAIGHT"), ("BRUSH", "PREMUL"), ("POLYLINE", "STRAIGHT")])
def test_mask_commit_is_one_undo_transaction(gesture, alpha_mode):
    source = bpy.data.images.new("Undo source", width=8, height=8, alpha=True)
    source.alpha_mode = alpha_mode
    source.pixels.foreach_set(np.ones(8 * 8 * 4, dtype=np.float32))
    source.pack()
    owner = bpy.data.objects.new("Mask undo owner", None)
    owner.empty_display_type = "IMAGE"
    owner.data = source
    bpy.context.scene.collection.objects.link(owner)
    shared = bpy.data.objects.new("Mask undo shared", None)
    shared.empty_display_type = "IMAGE"
    shared.data = source
    bpy.context.scene.collection.objects.link(shared)
    owner_name, shared_name, source_name = owner.name, shared.name, source.name
    before = image.image_pixels(source)
    options = mask.EditImageAlpha.bl_options
    assert options == {"UNDO"}

    def execute(operator, context):
        """Drive gesture completion without a window event in background bpy."""
        operator.gesture, operator.mode, operator.radius = gesture, "SUBTRACT", 2
        operator._source_object = owner
        operator._source_image = owner.data
        operator._source_matrix = owner.matrix_world.copy()
        operator._path = [(2, 2), (6, 2), (6, 6), (2, 6)]
        operator._path_samples = list(operator._path)
        return operator._complete(context, None)

    bpy.context.preferences.edit.use_global_undo = True
    with patch.object(mask.EditImageAlpha, "execute", execute, create=True), patch.object(
        mask.EditImageAlpha, "poll", classmethod(lambda cls, context: True)
    ), patch.object(image_gesture, "screen_path_to_image_pixels", side_effect=lambda path, *args, **kwargs: path), patch.object(
        mask, "screen_path_to_image_pixels", side_effect=lambda path, *args, **kwargs: path
    ), patch.object(mask, "create_image_edit_result", wraps=mask.create_image_edit_result) as create:
        bpy.utils.register_class(mask.EditImageAlpha)
        try:
            bpy.ops.ed.undo_push(message="Before Mask")
            assert bpy.ops.anyimage.edit_image_alpha("EXEC_DEFAULT", True) == {"FINISHED"}
            create.assert_called_once()
            result = bpy.data.objects[owner_name].data
            assert result.packed_file is not None and result.alpha_mode == alpha_mode
            assert bpy.data.objects[shared_name].data.name == source_name
            np.testing.assert_array_equal(image.image_pixels(bpy.data.images[source_name]), before)
            assert bpy.ops.ed.undo() == {"FINISHED"}
            assert bpy.data.objects[owner_name].data.name == source_name
            assert bpy.data.objects[owner_name].data.alpha_mode == alpha_mode
            np.testing.assert_array_equal(image.image_pixels(bpy.data.objects[owner_name].data), before)
        finally:
            bpy.utils.unregister_class(mask.EditImageAlpha)
            for name in (owner_name, shared_name):
                obj = bpy.data.objects.get(name)
                if obj is not None:
                    bpy.data.objects.remove(obj, do_unlink=True)
            source = bpy.data.images.get(source_name)
            if source is not None:
                bpy.data.images.remove(source)


def test_gesture_follows_renamed_empty_and_rejects_a_rebound_image():
    from types import SimpleNamespace

    image_a = bpy.data.images.new("Gesture source", width=2, height=2)
    image_b = bpy.data.images.new("Other image", width=2, height=2)
    owner = bpy.data.objects.new("Gesture owner", None)
    owner.empty_display_type = "IMAGE"
    owner.data = image_a
    gesture = SimpleNamespace(_source_object=owner, _source_image=image_a)
    try:
        owner.name = "Renamed during gesture"
        assert image_gesture.gesture_source(gesture) == owner
        owner.data = image_b
        with pytest.raises(ValueError, match="changed"):
            image_gesture.gesture_source(gesture)
    finally:
        bpy.data.objects.remove(owner)
        bpy.data.images.remove(image_a)
        bpy.data.images.remove(image_b)
