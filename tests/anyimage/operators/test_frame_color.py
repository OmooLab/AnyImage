"""Verify linear resampling and mixed byte/HDR Frame composition."""

from types import SimpleNamespace

import bpy
import numpy as np
import pytest
from mathutils import Matrix

from anyimage.common.image import image_rgba
from anyimage.common.color_space import srgb_to_linear_rgb, linear_rgb_to_srgb
from anyimage.operators.frame_tool import operators


@pytest.fixture
def frame_context(monkeypatch):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    monkeypatch.setattr(operators, "frame_output_size", lambda *_: (1, 1))
    monkeypatch.setattr(operators, "configured_max_frame_resolution", lambda _: 2)
    monkeypatch.setattr(operators, "frame_result_transform", lambda *_: (Matrix.Identity(4), 2.0))
    yield SimpleNamespace(
        region=SimpleNamespace(width=2, height=2),
        region_data=SimpleNamespace(
            perspective_matrix=Matrix.Identity(4), view_matrix=Matrix.Identity(4),
            is_perspective=False,
        ),
    )
    bpy.ops.wm.read_factory_settings(use_empty=True)


def image_empty(rgba, *, floating=False, depth=1):
    image = bpy.data.images.new("Frame source", width=2, height=2, alpha=True, float_buffer=floating)
    image.colorspace_settings.name = "Linear Rec.709" if floating else "sRGB"
    image.alpha_mode = "STRAIGHT"
    pixels = np.asarray(np.broadcast_to(rgba, (2, 2, 4)), dtype=np.float32)
    image.pixels.foreach_set(np.flipud(pixels).ravel())
    obj = bpy.data.objects.new(image.name, None)
    obj.empty_display_type = "IMAGE"
    obj.empty_display_size = 2.0
    obj.data = image
    obj.matrix_world = Matrix.Translation((0, 0, -depth))
    bpy.context.collection.objects.link(obj)
    return obj


def apply(context, sources):
    context.active_object = sources[-1]
    result = operators.apply_frame(context, sources, ((0, 2), (2, 2), (2, 0), (0, 0)))
    return image_rgba(result.data)[0, 0]


def test_frame_outside_active_image_skips_pixel_reads(frame_context, monkeypatch):
    active = image_empty((1, 0, 0, 1))
    other = image_empty((0, 1, 0, 1))
    frame_context.active_object = active
    monkeypatch.setattr(operators, "image_rgba", lambda _: pytest.fail("Unexpected pixel read"))
    with pytest.raises(operators.ImageEditWarning, match="does not overlap"):
        operators.apply_frame(frame_context, (other, active), ((4, 6), (6, 6), (6, 4), (4, 4)))


def test_frame_composites_two_empties_sharing_one_image(frame_context, monkeypatch):
    from unittest.mock import Mock

    active = image_empty((1, 0, 0, .5), floating=True)
    other = active.copy()
    bpy.context.collection.objects.link(other)
    read = Mock(wraps=operators.image_rgba)
    monkeypatch.setattr(operators, "image_rgba", read)

    result = apply(frame_context, (other, active))

    read.assert_called_once()
    np.testing.assert_allclose(result[3], .75, atol=1e-6)


def test_byte_resampling_averages_light_in_linear_space(frame_context):
    source = image_empty([[(0, 0, 0, 1), (1, 1, 1, 1)]])
    result = apply(frame_context, (source,))
    np.testing.assert_allclose(result, (*linear_rgb_to_srgb(np.full(3, .5)), 1), atol=1/255)


@pytest.mark.parametrize("floating_output", [False, True])
def test_mixed_byte_hdr_sources_use_active_image_encoding(frame_context, floating_output):
    byte = image_empty((.5, .25, 0, 1 if floating_output else .5), depth=2 if floating_output else 1)
    hdr = image_empty((1.5, .5, .25, .5 if floating_output else 1), floating=True,
                      depth=1 if floating_output else 2)
    byte_rgba, hdr_rgba = image_rgba(byte.data)[0, 0], image_rgba(hdr.data)[0, 0]
    byte_rgb = srgb_to_linear_rgb(byte_rgba[:3])
    if floating_output:
        sources = (byte, hdr)
        expected = hdr_rgba[:3] * hdr_rgba[3] + byte_rgb * (1 - hdr_rgba[3])
    else:
        sources = (hdr, byte)
        expected = linear_rgb_to_srgb(byte_rgb * byte_rgba[3] + hdr_rgba[:3] * (1 - byte_rgba[3]))
    result = apply(frame_context, sources)
    np.testing.assert_allclose(result, (*expected, 1), atol=1e-6 if floating_output else 1/255)
    assert sources[-1].data.is_float == floating_output


def sequence_empty(tmp_path, name, colors, timing, depth=1):
    from PIL import Image
    from anyimage.common.image import set_playback

    for number, color in enumerate(colors, 1):
        Image.new("RGBA", (2, 2), color).save(tmp_path / f"{name}.{number:04}.png")
    obj = image_empty((0, 0, 0, 0), depth=depth)
    obj.data = bpy.data.images.load(str(tmp_path / f"{name}.0001.png"))
    obj.data.source = "SEQUENCE"
    set_playback(obj, timing)
    return obj


def test_static_active_uses_displayed_animation_frame(frame_context, tmp_path):
    clip = sequence_empty(tmp_path, "clip", ["red", "blue"], (4, 0, 2, False), depth=2)
    active = image_empty((0, 0, 0, 0))
    bpy.context.scene.frame_set(5)
    np.testing.assert_allclose(apply(frame_context, (clip, active)), (0, 0, 1, 1))
    assert active.data.source != "SEQUENCE"
    assert not (tmp_path / "AnyImage").exists()


@pytest.mark.parametrize("cyclic, expected", [
    (True, ["blue", "red", "blue", "red"]),
    (False, ["red", "red", "blue", "blue"]),
])
def test_active_sequence_controls_range_and_other_clip_uses_scene_time(frame_context, tmp_path, cyclic, expected):
    from PIL import Image, ImageColor
    from anyimage.common.image import image_user_settings

    other = sequence_empty(tmp_path, "other", ["red", "blue"], (6, 0, 2, cyclic), depth=2)
    active = sequence_empty(tmp_path, "active", ["white"] + [(0, 0, 0, 0)] * 4, (5, 1, 4, True))
    bpy.ops.wm.save_as_mainfile(filepath=str(tmp_path / "project.blend"))
    frame_context.active_object = active
    progress = operators.apply_frame(frame_context, (other, active), ((0, 2), (2, 2), (2, 0), (0, 0)))
    assert list(progress)[-1][0] == 1
    assert active.data.source == "SEQUENCE"
    assert image_user_settings(active) == (5, 1, 4, True)
    assert bpy.context.scene.frame_current == 1
    assert len(bpy.context.scene.objects) == 1
    paths = sorted((tmp_path / "AnyImage/active_frame").glob("*.png"))
    assert [path.name for path in paths] == [f"frame.{i:04}.png" for i in range(2, 6)]
    for path, color in zip(paths, expected):
        with Image.open(path) as image:
            assert image.getpixel((0, 0)) == ImageColor.getcolor(color, "RGBA")


@pytest.mark.parametrize("cancel", [True, False])
def test_unfinished_sequence_keeps_original_objects(frame_context, tmp_path, cancel):
    active = sequence_empty(tmp_path, "clip", ["red", "blue", "white"], (1, 0, 3, False))
    original = active.data
    other = image_empty((0, 1, 0, 1), depth=2)
    bpy.ops.wm.save_as_mainfile(filepath=str(tmp_path / "project.blend"))
    frame_context.active_object = active
    progress = operators.apply_frame(frame_context, (other, active), ((0, 2), (2, 2), (2, 0), (0, 0)))
    while next(progress)[0] == 0:
        pass
    if cancel:
        progress.close()
    else:
        (tmp_path / "clip.0002.png").unlink()
        with pytest.raises(ValueError, match="Cannot read frame"):
            next(progress)
    assert active.data == original
    assert len(bpy.context.scene.objects) == 2
    assert not list((tmp_path / "AnyImage").iterdir())


def test_active_animation_reuses_static_background(frame_context, tmp_path):
    from PIL import Image

    background = image_empty((0, 1, 0, 1), depth=2)
    active = sequence_empty(tmp_path, "clip", ["red", (0, 0, 0, 0)], (1, 0, 2, False))
    bpy.ops.wm.save_as_mainfile(filepath=str(tmp_path / "project.blend"))
    frame_context.active_object = active
    progress = operators.apply_frame(frame_context, (background, active), ((0, 2), (2, 2), (2, 0), (0, 0)))
    assert list(progress)[-1][0] == 1
    for number, expected in enumerate([(255, 0, 0, 255), (0, 255, 0, 255)], 1):
        with Image.open(tmp_path / f"AnyImage/clip_frame/frame.{number:04}.png") as image:
            assert image.getpixel((0, 0)) == expected


def test_slow_frame_yields_before_writing_and_can_be_cancelled(frame_context, tmp_path, monkeypatch):
    active = sequence_empty(tmp_path, "clip", ["red", "blue"], (1, 0, 2, False))
    bpy.ops.wm.save_as_mainfile(filepath=str(tmp_path / "project.blend"))
    frame_context.active_object = active
    monkeypatch.setattr(operators, "frame_output_size", lambda *_: (2, 128))
    monkeypatch.setattr(operators, "perf_counter", iter((0.0, 0.1)).__next__)
    progress = operators.apply_frame(frame_context, (active,), ((0, 2), (2, 2), (2, 0), (0, 0)))
    assert next(progress)[0] == 0
    assert not list((tmp_path / "AnyImage").rglob("*.png"))
    progress.close()
    assert not list((tmp_path / "AnyImage").iterdir())


def test_repeat_frame_undo_redo_and_cleanup_after_reopen(frame_context, tmp_path):
    from pathlib import Path
    from PIL import Image
    from anyimage.common.animation import start_sequence_session
    from anyimage.operators.clean_sequences import unused_sequences, CleanUnusedSequences

    active = sequence_empty(tmp_path, "clip", ["red", "blue"], (1, 0, 2, False))
    name = active.name
    project = str(tmp_path / "project.blend")
    bpy.ops.wm.save_as_mainfile(filepath=project)
    frame_context.active_object = active
    quad = ((0, 2), (2, 2), (2, 0), (0, 0))
    bpy.ops.ed.undo_push(message="Original")
    for sources in ((active,), (image_empty((0, 1, 0, 1), depth=-1), active)):
        progress = operators.apply_frame(frame_context, sources, quad)
        assert list(progress)[-1][0] == 1
        bpy.ops.ed.undo_push(message="Frame")

    def current_frame():
        image = bpy.data.objects[name].data
        path = Path(bpy.path.abspath(image.filepath)).resolve()
        with Image.open(path) as frame:
            return path.parent, frame.getpixel((0, 0))

    first = tmp_path / "AnyImage/clip_frame"
    second = tmp_path / "AnyImage/clip_frame.001"
    assert current_frame() == (second, (0, 255, 0, 255))
    assert bpy.ops.ed.undo() == {"FINISHED"}
    assert current_frame() == (first, (255, 0, 0, 255))
    assert not unused_sequences()
    assert bpy.ops.ed.redo() == {"FINISHED"}
    assert current_frame() == (second, (0, 255, 0, 255))
    bpy.ops.wm.save_as_mainfile(filepath=project)
    assert not unused_sequences()
    bpy.app.handlers.load_post.append(start_sequence_session)
    try:
        bpy.ops.wm.open_mainfile(filepath=project)
        assert set(unused_sequences()) == {first}
        cleanup = SimpleNamespace(_unused=unused_sequences())
        assert CleanUnusedSequences.execute(cleanup, bpy.context) == {"FINISHED"}
        assert not first.exists()
        assert current_frame() == (second, (0, 255, 0, 255))
    finally:
        bpy.app.handlers.load_post.remove(start_sequence_session)
