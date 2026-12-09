import shutil
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import bpy
import numpy as np
from PIL import Image
import pytest

from anyimage.common.animation import animation_source, frame_range, sequence_frame
from anyimage.common.color_image import linear_color_rgba, create_material_color_image
from anyimage.common.color_space import srgb_to_linear_rgb
from anyimage.common.image import image_rgba, image_user_settings, set_playback
from anyimage.common.image_target import ImageEditTarget, object_image_texture
from anyimage.operators.convert_to_plane import ConvertToPlane
from anyimage.operators.extract_frames import ExtractFrames, extract_frames
from anyimage.operators.clipboard_image import operators as clipboard_ops
from anyimage.operators.upscale import UpscaleImage
from anyimage.operators.remove_background import RemoveImageBackground
from blendjob.result import JobResult
from blendjob.server import JobCancelled
from server.jobs import remove_background, upscale
from server.models import onnx_ben2, onnx_upscale
from tests.anyimage.server.support import FakeJobContext
from tests.support.image_texture import finish_steps, image_job_state, texture, texture_context


@pytest.mark.parametrize("offset,duration,expected", [
    (70, 24, (71, 24)), (90, 24, (74, 24)), (-5, 24, (1, 24)),
    (70, 1, (71, 1)), (2, 120, (1, 97)), (0, 0, (1, 97)),
])
def test_frame_range(offset, duration, expected):
    assert frame_range(1, 97, offset, duration) == expected


@pytest.mark.parametrize("source", ["MOVIE", "SEQUENCE"])
@pytest.mark.parametrize("operator", [RemoveImageBackground, UpscaleImage])
def test_unsaved_animation_stops_before_setup_or_submission(source, operator):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    job = image_job_state(operator, report=Mock(), request=Mock())
    with patch("anyimage.common.ai.editable_ai_image", return_value=SimpleNamespace(source=source)), \
            patch("anyimage.common.ai.invoke_ai_setup_if_needed") as setup:
        assert job.invoke(bpy.context, None) == {"CANCELLED"}
        assert job.execute(bpy.context) == {"CANCELLED"}
    setup.assert_not_called()
    job.request.assert_not_called()
    job.report.assert_called_with({"WARNING"}, "Save the Blender file before processing a video or image sequence")


def active_reference(name, image):
    obj = bpy.data.objects.new(name, None)
    obj.empty_display_type = "IMAGE"
    obj.data = image
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    return obj


@pytest.fixture
def empty(tmp_path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    for i in range(1001, 1006):
        Image.new("RGBA", (16, 8), (i - 900, 0, 87, 128)).save(tmp_path / f"clip{i}.png")
    image = bpy.data.images.load(str(tmp_path / "clip1001.png"))
    image.source = "SEQUENCE"
    obj = active_reference("Clip", image)
    set_playback(obj, (4, 1001, 3, True))
    bpy.ops.wm.save_as_mainfile(filepath=str(tmp_path / "project.blend"))
    yield obj
    bpy.ops.wm.read_factory_settings(use_empty=True)


def sequence_job(operator=RemoveImageBackground, context=None):
    job = image_job_state(operator)
    with patch(f"{operator.__module__}.model_job_parameters", return_value={}):
        job.parameters = finish_steps(job.request(context or bpy.context))
    return job


def remove(edit, directory):
    context = FakeJobContext(directory, "remove_background")
    with patch.object(onnx_ben2, "infer_alpha", return_value=np.full(edit._source["size"][::-1], .4, np.float32)):
        value = remove_background(context, dict(inputs=edit.parameters["inputs"], model="BEN2_BASE", device="cpu"))
    return JobResult(directory.name, directory, value)


@pytest.mark.parametrize("existing", [False, True])
def test_cancel_sequence_save(empty, tmp_path, existing):
    from anyimage.operators import remove_background as background_op

    original = empty.data
    original.name = "Cancel"
    edit = sequence_job()
    steps = edit.response(bpy.context, remove(edit, tmp_path / "job"))
    directory = tmp_path / "AnyImage/Cancel_removebg"
    first = directory / "frame.1002.png"
    if existing:
        directory.mkdir(parents=True)
        first.write_bytes(b"old")
    with patch.object(background_op, "push_edit_undo") as undo:
        assert next(steps)[0] == 1 / 3
        assert any(path != first for path in directory.parent.glob("*/frame.1002.png"))
        if existing:
            assert first.read_bytes() == b"old"
        steps.close()
        undo.assert_not_called()
    assert empty.data == original
    assert list(directory.parent.iterdir()) == ([directory] if existing else [])
    if existing:
        assert first.read_bytes() == b"old"


def test_save_as_during_sequence_edit(empty, tmp_path):
    edit = sequence_job()
    steps = edit.response(bpy.context, remove(edit, tmp_path / "job"))
    next(steps)
    bpy.ops.wm.save_as_mainfile(filepath=str(tmp_path / "other.blend"))
    with pytest.raises(RuntimeError, match="project path changed"):
        finish_steps(steps)
    assert not list((tmp_path / "AnyImage").iterdir())
    assert empty.data.filepath.endswith("clip1001.png")


def test_publish_failure_restores_previous_frames(empty, tmp_path):
    directory = tmp_path / "AnyImage/clip_removebg"
    directory.mkdir(parents=True)
    first = directory / "frame.1002.png"
    first.write_bytes(b"old")
    blocked = directory / "frame.1003.png"
    blocked.mkdir()
    edit = sequence_job()
    with pytest.raises(OSError):
        finish_steps(edit.response(bpy.context, remove(edit, tmp_path / "job")))
    assert set(directory.iterdir()) == {first, blocked}
    assert first.read_bytes() == b"old" and blocked.is_dir()
    assert empty.data.filepath.endswith("clip1001.png")


def test_sequence_overwrite(empty, tmp_path):
    empty.data.name = "ImageA"
    directory = tmp_path / "AnyImage/ImageA_removebg"
    directory.mkdir(parents=True)
    first = directory / "frame.1002.png"
    first.write_bytes(b"old")
    for name in ("frame.0001.png", "frame.1003.exr", "frame.10000.png", "frame.01002.png"):
        (directory / name).touch()
    unrelated = {"notes.txt", "other.1001.png", "frame.12.png", "frame.0002.jpg"}
    for name in unrelated:
        (directory / name).touch()
    (directory / "frame.1234.png").mkdir()
    edit = sequence_job()
    finish_steps(edit.response(bpy.context, remove(edit, tmp_path / "job")))
    assert Path(bpy.path.abspath(empty.data.filepath)).resolve() == first
    with Image.open(first) as frame:
        assert frame.size == (16, 8)
    assert {p.name for p in directory.iterdir()} == unrelated | {
        "frame.1002.png", "frame.1003.png", "frame.1004.png", "frame.1234.png",
    }

    set_playback(empty, (4, 1002, 1, True))
    edit = sequence_job()
    finish_steps(edit.response(bpy.context, remove(edit, tmp_path / "repeat")))
    assert {p.name for p in directory.iterdir()} == unrelated | {"frame.1003.png", "frame.1234.png"}
    with Image.open(directory / "frame.1003.png") as frame:
        assert frame.size == (16, 8)


def test_sequence_chain(empty, tmp_path):
    bpy.context.scene.view_settings.view_transform = "Standard"
    source = empty.data
    source.use_fake_user = True
    original_name = source.name
    bpy.context.scene.frame_set(4)
    user = empty.evaluated_get(bpy.context.evaluated_depsgraph_get()).image_user
    assert source.filepath_from_user(image_user=user).endswith("1002.png")
    edit = sequence_job()
    assert edit._temporary is None
    assert [Path(path).name for path in edit.parameters["inputs"]] == ["clip1002.png", "clip1003.png", "clip1004.png"]
    result = remove(edit, tmp_path / "job")
    finish_steps(edit.response(bpy.context, result))
    assert empty.data == source and empty.data.source == "SEQUENCE"
    assert image_user_settings(empty) == (4, 1001, 3, True)
    assert empty.use_empty_image_alpha
    project = bpy.data.filepath
    assert Path(bpy.path.abspath(empty.data.filepath)).resolve() == tmp_path / "AnyImage/clip_removebg/frame.1002.png"
    assert result.value == {"alpha": "alpha.npy"}
    assert np.load(result.file("alpha")).shape == (3, 8, 16)
    result.file("alpha").unlink()
    empty.use_empty_image_alpha = False
    edit = sequence_job(UpscaleImage)
    context = FakeJobContext(tmp_path / "job2", "upscale_image")
    with patch.object(onnx_upscale, "infer", side_effect=lambda _, image, **kw: image.convert("RGB")):
        value = upscale(context, dict(inputs=edit.parameters["inputs"], model="HAT_GAN_X4_SHARPER",
                                          device="cpu"))
    assert value == {"upscale": "upscale.npy"}
    finish_steps(edit.response(bpy.context, JobResult("job2", context.directory, value)))
    assert not empty.use_empty_image_alpha
    assert empty.data == source and source.use_fake_user and source.name == original_name
    assert empty.data.filepath.startswith("//AnyImage")
    assert ConvertToPlane.execute(Mock(), bpy.context) == {"FINISHED"}
    bpy.ops.wm.save_as_mainfile(filepath=project)
    moved = tmp_path / "moved"
    moved.mkdir()
    shutil.copy2(project, moved)
    shutil.copytree(tmp_path / "AnyImage", moved / "AnyImage")
    bpy.ops.wm.open_mainfile(filepath=str(moved / "project.blend"))
    node = object_image_texture(bpy.data.objects["Clip"])
    assert image_user_settings(node) == (4, 1001, 3, True)
    assert node.image.source == "SEQUENCE"
    assert Path(bpy.path.abspath(node.image.filepath)).is_relative_to(moved)
    assert node.image.colorspace_settings.name == "Linear Rec.709"
    media = animation_source(node.image, node)
    for i in range(3):
        with sequence_frame(media, i) as frame:
            assert tuple(frame.size) == (32, 16)
            expected = np.array([102 + i, 0, 87, 51], np.float32) / 255
            expected[:3] = srgb_to_linear_rgb(expected[:3])
            np.testing.assert_allclose(linear_color_rgba(frame)[0, 0], expected, atol=.0005)


def test_plane_then_shared_material_edit(empty, tmp_path):
    original = empty.data
    assert ConvertToPlane.execute(Mock(), bpy.context) == {"FINISHED"}
    plane = bpy.context.object
    other = plane.copy()
    bpy.context.collection.objects.link(other)
    node = object_image_texture(plane)
    assert node.image != original and node.image.filepath != original.filepath
    assert node.image.name.endswith("_color.exr")
    assert image_user_settings(node) == (4, 1001, 3, True)
    edit = sequence_job()
    finish_steps(edit.response(bpy.context, remove(edit, tmp_path / "job")))
    edit.cleanup()
    assert plane.active_material != other.active_material
    assert image_user_settings(object_image_texture(plane)) == (4, 1001, 3, True)
    assert image_user_settings(object_image_texture(other)) == (4, 1001, 3, True)


def test_missing_frame_and_stale_result(empty, tmp_path):
    edit = sequence_job()
    result = remove(edit, tmp_path / "job")
    empty.image_user.frame_offset += 1
    with pytest.raises(RuntimeError, match="Offset changed from 1001 to 1002"):
        finish_steps(edit.response(bpy.context, result))
    edit.cleanup()
    assert not list(result.directory.glob("*.png"))
    (tmp_path / "clip1003.png").unlink()
    with pytest.raises(FileNotFoundError):
        remove(sequence_job(), tmp_path / "broken")
    assert not (tmp_path / "broken/alpha.npy").exists()


@pytest.fixture
def movie_texture(texture, tmp_path):
    path = tmp_path / "movie.mp4"
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 10
    render = scene.render
    render.resolution_x, render.resolution_y, render.resolution_percentage = 32, 16, 100
    render.image_settings.file_format = "FFMPEG"
    render.ffmpeg.format = "MPEG4"
    render.ffmpeg.codec = "H264"
    render.ffmpeg.gopsize = 30
    render.filepath = str(path)
    render.use_file_extension = False
    scene.view_settings.view_transform = "Standard"
    strips = scene.sequence_editor_create().strips
    for i in range(10):
        strip = strips.new_effect("Gray", "COLOR", 1, i + 1, frame_end=i + 2)
        strip.color = (i * 20 / 255,) * 3
    bpy.ops.render.render(animation=True)
    scene.sequence_editor_clear()
    texture.image = bpy.data.images.load(str(path))
    set_playback(texture, (7, 5, 3, False))
    bpy.ops.wm.save_as_mainfile(filepath=str(tmp_path / "project.blend"))
    return texture


@pytest.mark.parametrize("fixture,width", [("empty", 16), ("movie_texture", 32)])
def test_animated_input_limit(request, fixture, width, monkeypatch):
    owner = request.getfixturevalue(fixture)
    context = bpy.context if fixture == "empty" else texture_context(owner)
    for module in ("remove_background", "upscale"):
        monkeypatch.setattr(f"anyimage.operators.{module}.model_job_parameters", lambda _: {})
    limit = "anyimage.operators.upscale.configured_max_ai_input_size"
    monkeypatch.setattr(limit, lambda _: width)
    job = image_job_state(UpscaleImage)
    with pytest.raises(ValueError, match="Maximum AI Input Size"):
        finish_steps(job.request(context))
    if fixture == "movie_texture":
        assert image_job_state(ExtractFrames, after_extract="NONE").execute(context) == {"FINISHED"}
    background = image_job_state(RemoveImageBackground)
    parameters = finish_steps(background.request(context))
    assert "max_input_size" not in parameters
    assert "media" not in parameters and "alpha_mode" not in parameters
    background.cleanup()
    monkeypatch.setattr(limit, lambda _: width + 1)
    parameters = finish_steps(job.request(context))
    assert "max_input_size" not in parameters
    assert len(parameters["inputs"]) == 3
    job.cleanup()


@pytest.mark.parametrize("source", ["MOVIE", "SEQUENCE", "FILE"])
def test_extract_frames_menu(source):
    from anyimage.ai_ui import ImageMenu
    from anyimage.menus import ImageMenuLite

    obj = SimpleNamespace(type="EMPTY", empty_display_type="IMAGE", data=SimpleNamespace(source=source, get=lambda key: None))
    context = SimpleNamespace(mode="OBJECT", object=obj)
    with patch("anyimage.ai_ui.draw_image_actions"):
        for menu in (ImageMenu, ImageMenuLite):
            layout = Mock()
            menu.draw(SimpleNamespace(layout=layout), context)
            first = call.operator(ConvertToPlane.bl_idname, icon="IMAGE_PLANE")
            if source == "MOVIE":
                assert layout.method_calls[:3] == [
                    call.operator(ExtractFrames.bl_idname, icon="RENDER_ANIMATION"), call.separator(), first,
                ]
            else:
                assert layout.method_calls[0] == first
                assert all(item.args[0] != ExtractFrames.bl_idname for item in layout.operator.call_args_list)
    context.space_data = SimpleNamespace(type="NODE_EDITOR")
    assert not ExtractFrames.poll(context)


def test_paste_and_extract_movie(movie_texture, tmp_path):
    context = SimpleNamespace(area=SimpleNamespace(type="VIEW_3D"), mode="OBJECT", space_data=None,
                              scene=bpy.context.scene, collection=bpy.context.collection,
                              view_layer=bpy.context.view_layer)
    context.scene.frame_set(20)
    path = tmp_path / "movie.mp4"
    operator = Mock(location=(1, 2, 3))
    with patch.object(clipboard_ops, "read_clipboard_file", return_value=path), \
            patch.object(clipboard_ops, "read_clipboard_image") as thumbnail:
        assert clipboard_ops.PasteClipboardImage.execute(operator, context) == {"FINISHED"}
        thumbnail.assert_not_called()
    obj = bpy.context.object
    assert tuple(obj.location) == (1, 2, 3)
    assert obj.data.filepath == str(path) and not obj.data.packed_file
    assert image_user_settings(obj) == (20, 0, 10, True)
    assert ExtractFrames.poll(bpy.context)
    movie_texture.image = obj.data
    set_playback(obj, (7, 5, 3, False))
    bpy.utils.register_class(ExtractFrames)
    try:
        bpy.ops.ed.undo_push(message="Before extraction")
        assert bpy.ops.anyimage.extract_frames("EXEC_DEFAULT", True) == {"FINISHED"}
        assert obj.data.source == "SEQUENCE" and obj.data.filepath.startswith("//")
        assert movie_texture.image.source == "MOVIE"
        assert not ExtractFrames.poll(bpy.context)
        assert image_user_settings(obj) == (7, 5, 3, True) and obj.image_user.use_auto_refresh
        files = sorted((tmp_path / "AnyImage").glob("*/frame.*.png"))
        assert [p.name for p in files] == [f"frame.{i:04}.png" for i in range(6, 9)]
        for i, file in enumerate(files, 5):
            with Image.open(file) as frame:
                red, _, _, alpha = frame.getpixel((0, 0))
                assert abs(red - i * 20) < 5 and alpha == 255
        assert bpy.ops.ed.undo() == {"FINISHED"}
        assert bpy.context.object.data.source == "MOVIE"
        assert bpy.ops.ed.redo() == {"FINISHED"}
        assert bpy.context.object.data.source == "SEQUENCE"
    finally:
        bpy.utils.unregister_class(ExtractFrames)


@pytest.mark.parametrize("shared", [False, True])
def test_extract_frames_keeps_original_empty_when_selection_changes(movie_texture, shared):
    original = movie_texture.image
    movie_texture.image = None
    other = active_reference("Other", original if shared else bpy.data.images.new("Still", 4, 4))
    other_image = other.data
    other_playback = image_user_settings(other)
    clip = active_reference("Clip", original)
    clip.select_set(True)
    set_playback(clip, (7, 5, 3, False))
    context = SimpleNamespace(object=clip, window=None, window_manager=Mock())
    operator = image_job_state(ExtractFrames, after_extract="NONE", report=Mock())
    ui = SimpleNamespace(app=SimpleNamespace(background=False), types=bpy.types)
    with patch("anyimage.common.frame_progress.bpy", ui):
        assert operator.execute(context) == {"RUNNING_MODAL"}
    timer = SimpleNamespace(type="TIMER", timer=operator._progress.timer)
    assert operator.modal(context, timer) == {"RUNNING_MODAL"}
    clip.select_set(False)
    other.select_set(True)
    bpy.context.view_layer.objects.active = other
    bpy.context.view_layer.update()
    context.object = bpy.context.object
    for _ in range(2):
        assert operator.modal(context, timer) == {"RUNNING_MODAL"}
    assert operator.modal(context, timer) == {"FINISHED"}, operator.report.call_args
    operator.report.assert_not_called()
    assert clip.data.source == "SEQUENCE"
    assert image_user_settings(clip) == (7, 5, 3, True)
    assert len(list(Path(bpy.path.abspath(clip.data.filepath)).parent.glob("frame.*.png"))) == 3
    assert bpy.context.object == other and other.select_get() and not clip.select_get()
    assert other.data == other_image and image_user_settings(other) == other_playback
    assert other.data.source == ("MOVIE" if shared else "GENERATED")


@pytest.mark.parametrize("existing", [False, True])
def test_interrupted_extraction(movie_texture, tmp_path, existing):
    obj = active_reference("Clip", movie_texture.image)
    target = ImageEditTarget.bind(bpy.context)
    media = animation_source(obj.data, obj)
    old = tmp_path / "AnyImage" / media["name"] / "frame.9999.png"
    if existing:
        old.parent.mkdir(parents=True)
        old.write_bytes(b"old")
    for cancel in (True, False):
        frames = extract_frames(target, media)
        next(frames)
        if cancel:
            frames.close()
        else:
            obj.image_user.frame_start += 1
            with pytest.raises(RuntimeError, match="changed"):
                list(frames)
        if existing:
            assert old.read_bytes() == b"old"
        else:
            assert not list((tmp_path / "AnyImage").iterdir())
        assert obj.data == movie_texture.image and obj.data.source == "MOVIE"
    bpy.ops.wm.read_factory_settings(use_empty=True)
    assert ExtractFrames.execute(Mock(), bpy.context) == {"CANCELLED"}


@pytest.mark.parametrize("movie_first", [False, True])
def test_remove_background_on_plane_and_movie(movie_texture, tmp_path, movie_first):
    from anyimage.runtime import JobOperator, runtime

    movie = active_reference("Movie", movie_texture.image)
    set_playback(movie, (7, 5, 3, False))
    source = active_reference("Plane", movie.data)
    set_playback(source, (7, 5, 3, False))
    assert ConvertToPlane.execute(Mock(), bpy.context) == {"FINISHED"}
    plane = bpy.context.object
    node = object_image_texture(plane)
    jobs = []
    if not movie_first:
        jobs.append(sequence_job())
    bpy.context.view_layer.objects.active = movie
    target = ImageEditTarget.bind(bpy.context)
    frames = extract_frames(target, animation_source(movie.data, movie), "remove_background")
    next(frames)
    if movie_first:
        bpy.context.view_layer.objects.active = plane
        jobs.append(sequence_job())

    def submit(operator, context):
        jobs.append(sequence_job(context=context))
        return {"FINISHED"}

    bpy.utils.register_class(RemoveImageBackground)
    try:
        with patch.object(runtime, "can_submit", return_value=True), patch.object(JobOperator, "execute", submit):
            finish_steps(frames)
    finally:
        bpy.utils.unregister_class(RemoveImageBackground)
    assert bpy.context.object == (plane if movie_first else movie)
    assert [job._image_target.owner for job in jobs] == [node, movie]
    for index, job in enumerate(reversed(jobs) if movie_first else jobs):
        finish_steps(job.response(bpy.context, remove(job, tmp_path / f"job{index}")))
        job.cleanup()
    for owner, image, suffix in ((node, node.image, ".exr"), (movie, movie.data, ".png")):
        path = Path(bpy.path.abspath(image.filepath))
        assert path.parent.name.endswith("_removebg") and path.name == "frame.0006" + suffix
        assert len(list(path.parent.glob("frame.*" + suffix))) == 3
        with sequence_frame(animation_source(image, owner), 0) as first:
            np.testing.assert_allclose(image_rgba(first)[..., 3], .4, atol=1 / 255)
    assert image_user_settings(node) == image_user_settings(movie) == (7, 5, 3, True)


def test_movie_texture(movie_texture, tmp_path):
    texture = movie_texture
    original = texture.image
    obj = active_reference("Movie", texture.image)
    set_playback(obj, (7, 5, 3, False))
    assert ConvertToPlane.execute(Mock(), bpy.context) == {"FINISHED"}
    node = object_image_texture(bpy.context.object)
    assert node.image.source == "SEQUENCE" and node.image != texture.image
    assert node.image.colorspace_settings.name == "Linear Rec.709"
    assert node.image.filepath.endswith("frame.0006.exr")
    assert image_user_settings(node) == (7, 5, 3, True)
    assert node.image_user.use_auto_refresh
    assert image_user_settings(texture) == (7, 5, 3, False)
    context = texture_context(texture)
    assert ExtractFrames.poll(context)
    assert image_job_state(ExtractFrames, after_extract="NONE").execute(context) == {"FINISHED"}
    edit = sequence_job(context=context)
    assert not texture.image.is_dirty
    extracted = Path(edit.parameters["inputs"][0])
    assert extracted.parent == tmp_path / "AnyImage/movie"
    result = remove(edit, tmp_path / "job")
    finish_steps(edit.response(bpy.context, result))
    edit.cleanup()
    assert extracted.is_file()
    assert texture.image == original and original.source == "SEQUENCE"
    assert image_user_settings(texture) == (7, 5, 3, True)
    for i in range(1, 4):
        with Image.open(tmp_path / "AnyImage/movie_removebg" / f"frame.{i + 5:04}.png") as image:
            assert abs(image.getpixel((0, 0))[0] - (i + 4) * 20) < 5


@pytest.mark.parametrize("operation", [RemoveImageBackground, UpscaleImage])
@pytest.mark.parametrize("cancel", [True, False])
def test_movie_extraction_then_edit(movie_texture, operation, cancel, tmp_path):
    context = texture_context(movie_texture)
    context.window_manager = Mock()
    context.window = None
    job = image_job_state(operation, report=Mock())
    extract = image_job_state(ExtractFrames, after_extract=operation.job_type, report=Mock())
    ui = SimpleNamespace(app=SimpleNamespace(background=False), types=bpy.types)
    with patch("anyimage.common.ai.bpy", data=bpy.data) as api:
        api.ops.anyimage.extract_frames.return_value = {"RUNNING_MODAL"}
        assert job.execute(context) == {"FINISHED"}
        api.ops.anyimage.extract_frames.assert_called_once_with(after_extract=operation.job_type)
    with patch("anyimage.common.frame_progress.bpy", ui):
        assert extract.execute(context) == {"RUNNING_MODAL"}
    timer = SimpleNamespace(type="TIMER")
    assert extract.modal(context, timer) == {"RUNNING_MODAL"}
    assert len(list((tmp_path / "AnyImage").glob("*/frame.*.png"))) == 1
    with patch("anyimage.operators.extract_frames.bpy", context=bpy.context) as api:
        if cancel:
            assert extract.modal(context, SimpleNamespace(type="ESC")) == {"PASS_THROUGH"}
            extract.cancel(context)
            assert not api.ops.anyimage.mock_calls
            assert not list((tmp_path / "AnyImage").iterdir())
            assert movie_texture.image.source == "MOVIE"
        else:
            other = movie_texture.id_data.nodes.new("ShaderNodeTexImage")
            movie_texture.id_data.nodes.active = other
            jobs = []
            followup = getattr(api.ops.anyimage, operation.bl_idname.split(".")[1])
            followup.side_effect = lambda: jobs.append(sequence_job(operation))
            for _ in range(2):
                assert extract.modal(context, timer) == {"RUNNING_MODAL"}
            assert extract.modal(context, timer) == {"FINISHED"}
            followup.assert_called_once_with()
            assert movie_texture.image.source == "SEQUENCE"
            assert image_user_settings(movie_texture) == (7, 5, 3, True)
            edit, = jobs
            assert edit._image_target.owner == movie_texture and edit._image_target.object_owner is None
            assert movie_texture.id_data.nodes.active == other
            assert [Path(path).name for path in edit.parameters["inputs"]] == [f"frame.{i:04}.png" for i in (6, 7, 8)]
            edit.cleanup()
            assert len(list((tmp_path / "AnyImage").glob("*/frame.*.png"))) == 3
    assert extract._progress is None


def test_sequence_undo_redo_and_parallel_result(empty, tmp_path):
    bpy.ops.ed.undo_push(message="Before sequence")
    edit = sequence_job()
    stale = sequence_job()
    result = remove(edit, tmp_path / "job")
    other = remove(stale, tmp_path / "other")
    finish_steps(edit.response(bpy.context, result))
    with pytest.raises(RuntimeError, match="changed"):
        finish_steps(stale.response(bpy.context, other))
    stale.cleanup()
    assert bpy.ops.ed.undo() == {"FINISHED"}
    assert image_user_settings(bpy.data.objects["Clip"]) == (4, 1001, 3, True)
    assert bpy.ops.ed.redo() == {"FINISHED"}
    assert image_user_settings(bpy.data.objects["Clip"]) == (4, 1001, 3, True)
    assert (tmp_path / "AnyImage/clip_removebg/frame.1004.png").is_file()


def test_plane_undo_redo(empty):
    set_playback(empty, (76, 1001, 2, False), refresh=False)
    bpy.utils.register_class(ConvertToPlane)
    try:
        bpy.ops.ed.undo_push(message="Before plane")
        assert bpy.ops.anyimage.convert_to_plane("EXEC_DEFAULT", True) == {"FINISHED"}
        assert bpy.ops.ed.undo() == {"FINISHED"}
        restored = bpy.data.objects["Clip"]
        assert image_user_settings(restored) == (76, 1001, 2, False)
        assert not restored.image_user.use_auto_refresh
        assert bpy.ops.ed.redo() == {"FINISHED"}
        node = object_image_texture(bpy.data.objects["Clip"])
        assert image_user_settings(node) == (76, 1001, 2, True)
        assert node.image_user.use_auto_refresh
        for frame, number in [(75, 1003), (76, 1002), (77, 1003), (78, 1002)]:
            bpy.context.scene.frame_set(frame)
            evaluated = node.id_data.evaluated_get(bpy.context.evaluated_depsgraph_get()).nodes[node.name]
            path = Path(node.image.filepath_from_user(image_user=evaluated.image_user))
            assert path.name == f"frame.{number:04}.exr" and path.exists()
    finally:
        bpy.utils.unregister_class(ConvertToPlane)


def test_cancelled_job_removes_incomplete_npy(empty, tmp_path):
    edit = sequence_job()
    context = FakeJobContext(tmp_path / "job", "remove_background")
    with patch.object(onnx_ben2, "infer_alpha", side_effect=[
        np.ones((8, 16), np.float32), JobCancelled("cancelled"),
    ]), pytest.raises(JobCancelled):
        remove_background(context, dict(inputs=edit.parameters["inputs"], model="BEN2_BASE", device="cpu"))
    assert not (context.directory / "alpha.npy").exists()


@pytest.mark.parametrize("existing", [False, True])
def test_failed_write_releases_partial_frames(empty, tmp_path, existing):
    first = tmp_path / "AnyImage/clip_removebg/frame.1002.png"
    if existing:
        first.parent.mkdir(parents=True)
        first.write_bytes(b"old")
    edit = sequence_job()
    result = remove(edit, tmp_path / "job")
    original = Image.Image.save

    def save(frame, path, **kwargs):
        if path.name == "frame.1003.png":
            raise OSError("disk full")
        original(frame, path, **kwargs)

    with patch.object(Image.Image, "save", save), pytest.raises(OSError):
        finish_steps(edit.response(bpy.context, result))
    edit.cleanup()
    if existing:
        assert list(first.parent.iterdir()) == [first] and first.read_bytes() == b"old"
    else:
        assert not first.parent.exists()
    assert empty.data.filepath.endswith("clip1001.png")


def test_sequence_starts_at_scene_frame_76(empty, tmp_path):
    bpy.context.scene.frame_set(76)
    set_playback(empty, (76, 1001, 2, False))
    edit = sequence_job()
    finish_steps(edit.response(bpy.context, remove(edit, tmp_path / "job")))
    assert image_user_settings(empty) == (76, 1001, 2, True)
    for frame, number in [(None, 1002), (75, 1003), (74, 1002), (76, 1002), (77, 1003), (78, 1002)]:
        if frame is not None:
            bpy.context.scene.frame_set(frame)
        user = empty.evaluated_get(bpy.context.evaluated_depsgraph_get()).image_user
        path = Path(empty.data.filepath_from_user(image_user=user))
        assert path.name == f"frame.{number:04}.png" and path.exists()
        with Image.open(path) as frame_pixels:
            assert frame_pixels.getpixel((0, 0)) == (number - 900, 0, 87, 51)


def test_sequence_shared_during_job_keeps_original(empty, tmp_path):
    original = empty.data
    path = original.filepath
    original.use_view_as_render = True
    edit = sequence_job()
    result = remove(edit, tmp_path / "job")
    other = empty.copy()
    bpy.context.collection.objects.link(other)
    finish_steps(edit.response(bpy.context, result))
    assert empty.data != original
    assert empty.data.use_view_as_render
    assert other.data == original and original.filepath == path
    assert image_user_settings(other) == (4, 1001, 3, True)


def test_sequence_in_place_rollback(empty, tmp_path):
    first = tmp_path / "AnyImage/clip_removebg/frame.1002.png"
    first.parent.mkdir(parents=True)
    first.write_bytes(b"old")
    original = empty.data
    path = original.filepath
    edit = sequence_job()
    result = remove(edit, tmp_path / "job")
    with patch("anyimage.common.image.refresh_image_content", side_effect=RuntimeError("failed")):
        with pytest.raises(RuntimeError, match="failed"):
            finish_steps(edit.response(bpy.context, result))
    edit.cleanup()
    assert empty.data == original and original.filepath == path
    assert list(first.parent.iterdir()) == [first] and first.read_bytes() == b"old"
    assert image_user_settings(empty) == (4, 1001, 3, True)


def test_playback_keyframes_are_rejected(empty):
    empty.image_user.keyframe_insert("frame_offset")
    with pytest.raises(ValueError, match="playback"):
        sequence_job()


@pytest.mark.parametrize("view", ["Standard", "AgX"])
def test_plane_colors_match_still(empty, tmp_path, view):
    bpy.context.scene.view_settings.view_transform = view
    still = bpy.data.images.load(str(tmp_path / "clip1002.png"), check_existing=False)
    color = create_material_color_image(still, linear=True)
    assert color.packed_file and color.colorspace_settings.name == "Linear Rec.709"
    expected = image_rgba(color)
    assert ConvertToPlane.execute(Mock(), bpy.context) == {"FINISHED"}
    node = object_image_texture(bpy.context.object)
    assert image_user_settings(node) == (4, 1001, 3, True)
    assert not node.image.packed_file and node.image.colorspace_settings.name == "Linear Rec.709"
    with sequence_frame(animation_source(node.image, node), 0) as first:
        np.testing.assert_array_equal(image_rgba(first), expected)


@pytest.mark.parametrize("media", ["empty", "movie_texture"])
def test_convert_to_plane_keeps_new_selection(request, media):
    item = request.getfixturevalue(media)
    if media == "movie_texture":
        item = active_reference("Video", item.image)
        set_playback(item, (7, 5, 3, False))
    name = item.name
    item.select_set(True)
    context = SimpleNamespace(object=item, window=None, window_manager=Mock(), scene=bpy.context.scene,
                              collection=bpy.context.collection, view_layer=bpy.context.view_layer)
    operator = image_job_state(ConvertToPlane, report=Mock())
    ui = SimpleNamespace(app=SimpleNamespace(background=False), types=bpy.types)
    with patch("anyimage.common.frame_progress.bpy", ui):
        assert operator.execute(context) == {"RUNNING_MODAL"}
    timer = SimpleNamespace(type="TIMER", timer=operator._progress.timer)
    assert operator.modal(context, timer) == {"RUNNING_MODAL"}
    item.select_set(False)
    image = bpy.data.images.new("Still", 4, 4)
    other = active_reference("Other", image)
    other.select_set(True)
    bpy.context.view_layer.update()
    assert other.select_get()
    context.object = other
    context.selected_objects = [other]
    for _ in range(2):
        assert operator.modal(context, timer) == {"RUNNING_MODAL"}
    assert operator.modal(context, timer) == {"FINISHED"}, operator.report.call_args
    plane = bpy.data.objects[name]
    assert object_image_texture(plane).image.source == "SEQUENCE"
    assert bpy.context.object == other and other.data == image
    bpy.context.view_layer.update()
    assert other.select_get()
    assert not plane.select_get()


@pytest.mark.parametrize("outcome", ["finish", "cancel", "error", "changed", "refresh", "alpha", "space", "replaced"])
def test_plane_progress(empty, tmp_path, outcome):
    from anyimage.operators import convert_to_plane as plane

    context = SimpleNamespace(object=empty, window=None, window_manager=Mock(), scene=bpy.context.scene,
                              collection=bpy.context.collection, selected_objects=[], view_layer=bpy.context.view_layer)
    operator = image_job_state(ConvertToPlane, report=Mock())
    ui = SimpleNamespace(app=SimpleNamespace(background=False), types=bpy.types)
    source = empty.data
    before = set(bpy.data.images)
    with patch("anyimage.common.frame_progress.bpy", ui):
        assert operator.execute(context) == {"RUNNING_MODAL"}
    progress = operator._progress
    timer = SimpleNamespace(type="TIMER", timer=progress.timer)
    assert operator.modal(context, SimpleNamespace(type="TIMER", timer=object())) == {"PASS_THROUGH"}
    assert not (tmp_path / "AnyImage").exists()
    assert operator.modal(context, timer) == {"RUNNING_MODAL"}
    directory, = (tmp_path / "AnyImage").iterdir()
    assert len(list(directory.glob("*.exr"))) == 1 and empty.data == source
    header = Mock()
    with patch.object(progress, "active", [SimpleNamespace(window=context.window), progress]):
        progress.draw(header, context)
        header.layout.row.assert_not_called()
    progress.draw(header, context)
    row = header.layout.row.return_value
    assert row.ui_units_x == 15
    row.progress.assert_called_once_with(factor=1 / 3, type="BAR", text="Converting to Plane 1/3")
    if outcome == "cancel":
        assert operator.modal(context, SimpleNamespace(type="ESC")) == {"PASS_THROUGH"}
        operator.cancel(context)
    elif outcome == "error":
        (tmp_path / "clip1003.png").unlink()
        assert operator.modal(context, timer) == {"CANCELLED"}
    else:
        for count in (2, 3):
            assert operator.modal(context, timer) == {"RUNNING_MODAL"}
            assert len(list(directory.glob("*.exr"))) == count and empty.data == source
        if outcome != "finish":
            if outcome == "changed":
                empty.image_user.frame_offset += 1
            elif outcome == "refresh":
                empty.image_user.use_auto_refresh = False
            elif outcome == "alpha":
                source.alpha_mode = "NONE"
            elif outcome == "replaced":
                empty.data = source.copy()
                source = empty.data
                before.add(source)
            else:
                source.colorspace_settings.name = "Non-Color"
            assert operator.modal(context, timer) == {"CANCELLED"}
        else:
            with patch.object(plane, "apply_material_preview"):
                assert operator.modal(context, timer) == {"FINISHED"}
            assert object_image_texture(bpy.context.object).image.source == "SEQUENCE"
    if outcome != "finish":
        assert not directory.exists() and empty.data == source
        assert set(bpy.data.images) == before
    context.window_manager.event_timer_remove.assert_called_once_with(timer.timer)
    assert progress.draw is None and operator._progress is None


@pytest.mark.parametrize("operator", [RemoveImageBackground, UpscaleImage])
def test_linear_sequence_matches_still_ai(empty, tmp_path, operator, monkeypatch):
    from anyimage.common.hdr_image import save_hdr_image
    from anyimage.operators import remove_background as background_op, upscale as upscale_op

    for index, peak in enumerate((2.0, 7.0)):
        pixels = np.full((8, 16, 4), (peak, .25, -.02, .5), np.float32)
        pixels[0, 0] = (.12, .18, .32, 1)
        save_hdr_image(pixels, tmp_path / f"linear.{index + 1:04}.exr")
    first = str(tmp_path / "linear.0001.exr")
    empty.data = bpy.data.images.load(first, check_existing=False)
    empty.data.source = "SEQUENCE"
    set_playback(empty, (76, 0, 2, True))
    background = operator == RemoveImageBackground
    module = background_op if background else upscale_op
    server = remove_background if background else upscale
    model = "BEN2_BASE" if background else "HAT_GAN_X4_SHARPER"
    monkeypatch.setattr(module, "model_job_parameters", lambda _: dict(model=model, device="cpu"))
    monkeypatch.setattr(onnx_ben2, "infer_alpha", lambda *_: np.full((8, 16), .4, np.float32))
    monkeypatch.setattr(onnx_upscale, "infer", lambda _, rgb, **kw: rgb)
    job = image_job_state(operator)
    steps = job.request(bpy.context)
    assert next(steps)[0] == 0.5
    other_image = bpy.data.images.new("Other", 4, 4)
    other = active_reference("Other", other_image)
    parameters = finish_steps(steps)
    try:
        context = FakeJobContext(tmp_path / "animated", operator.job_type)
        value = server(context, parameters)
        result = JobResult("animated", context.directory, value)
        steps = job.response(bpy.context, result)
        assert next(steps)[0] == 0.5
        assert finish_steps(steps)
        assert bpy.context.object == other and other.data == other_image
        assert empty.data.colorspace_settings.name == "Linear Rec.709"
        assert image_user_settings(empty) == (76, 0, 2, True)
        output = animation_source(empty.data, empty)
        for index in range(2):
            path = tmp_path / f"linear.{index + 1:04}.exr"
            still = active_reference("Still", bpy.data.images.load(str(path), check_existing=False))
            single = image_job_state(operator)
            try:
                request = finish_steps(single.request(bpy.context))
                np.testing.assert_array_equal(np.load(request["inputs"][0]), np.load(parameters["inputs"][index]))
                context = FakeJobContext(tmp_path / f"single{index}", operator.job_type)
                value = server(context, request)
                list(single.response(bpy.context, JobResult("still", context.directory, value)))
                with sequence_frame(output, index) as frame:
                    np.testing.assert_allclose(image_rgba(frame), image_rgba(still.data), atol=1e-5)
                    assert image_rgba(frame)[-1, -1, 0] > .7
            finally:
                single.cleanup()
            assert not Path(request["inputs"][0]).parent.exists()
            still.data.reload()
            assert still.data.packed_file
    finally:
        job.cleanup()
    assert not Path(parameters["inputs"][0]).parent.exists()


def test_plane_sequence_failure_cleans_up(empty, tmp_path):
    original = empty.data
    (tmp_path / "clip1003.png").unlink()
    before = set(bpy.data.images)
    operator = Mock()
    assert ConvertToPlane.execute(operator, bpy.context) == {"CANCELLED"}
    assert empty.data == original and set(bpy.data.images) == before
    assert not list((tmp_path / "AnyImage").iterdir())


def test_unsaved_plane_keeps_source(tmp_path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    try:
        path = tmp_path / "clip0001.png"
        Image.new("RGBA", (4, 4)).save(path)
        source = bpy.data.images.load(str(path))
        source.source = "SEQUENCE"
        owner = active_reference("Clip", source)
        operator = Mock()
        assert ConvertToPlane.execute(operator, bpy.context) == {"CANCELLED"}
        operator.report.assert_called_once_with({"WARNING"}, "Save the Blender file before processing a video or image sequence")
        assert owner.data == source
    finally:
        bpy.ops.wm.read_factory_settings(use_empty=True)


def test_invalid_second_mask_keeps_source(empty, tmp_path):
    job = sequence_job()
    result = remove(job, tmp_path / "job")
    masks = np.load(result.file("alpha"))
    masks[1, 0, 0] = np.nan
    np.save(result.file("alpha"), masks)
    with pytest.raises(RuntimeError, match="Invalid background alpha"):
        finish_steps(job.response(bpy.context, result))
    assert not (tmp_path / "AnyImage/clip_removebg").exists()
    assert empty.data.filepath.endswith("clip1001.png")
    job.cleanup()


@pytest.mark.parametrize("shape", [(2, 16, 32, 4), (3, 16, 31, 4), (3, 16, 32, 3)])
def test_invalid_upscale_sequence(empty, tmp_path, shape):
    edit = sequence_job(UpscaleImage)
    np.save(tmp_path / "upscale.npy", np.zeros(shape, np.uint8))
    with pytest.raises((RuntimeError, ValueError), match="sequence result|upscale result"):
        finish_steps(edit.response(bpy.context, JobResult("bad", tmp_path, {"upscale": "upscale.npy"})))
    edit.cleanup()
    assert empty.data.filepath.endswith("clip1001.png")
    assert not (tmp_path / "AnyImage/clip_upscale").exists()


@pytest.mark.parametrize("mode", ["STRAIGHT", "NONE", "PREMUL"])
def test_direct_sequence_alpha_mode(empty, tmp_path, mode):
    empty.data.alpha_mode = mode
    job = sequence_job()
    parameters = job.parameters
    assert parameters.get("alpha_mode", "STRAIGHT") == mode
    assert ("alpha_mode" in parameters) == (mode != "STRAIGHT")
    from server.media import job_frames

    frames = job_frames(FakeJobContext(tmp_path, "remove_background"), parameters, progress_start=0.35)
    if mode == "PREMUL":
        with pytest.raises(ValueError, match="straight alpha"):
            next(frames)
    else:
        rgba = next(frames)
        assert rgba[0, 0, 3] == (255 if mode == "NONE" else 128)


@pytest.mark.parametrize("scene_frame,red", [(3, 104), (4, 102), (5, 103), (7, 102)])
def test_current_sequence_frame(empty, tmp_path, scene_frame, red):
    bpy.context.scene.frame_set(scene_frame)
    before = set(bpy.data.images)
    target, rgba = ImageEditTarget.capture(bpy.context)
    assert round(rgba[0, 0, 0] * 255) == red
    assert target.image == empty.data and empty.data.source == "SEQUENCE"
    assert set(bpy.data.images) == before and not (tmp_path / "AnyImage").exists()


def test_current_movie_frame(movie_texture, tmp_path):
    bpy.context.scene.frame_set(8)
    before = set(bpy.data.images)
    target, rgba = ImageEditTarget.capture(texture_context(movie_texture))
    assert abs(rgba[0, 0, 0] * 255 - 120) < 5
    assert target.image == movie_texture.image and target.image.source == "MOVIE"
    assert set(bpy.data.images) == before and not (tmp_path / "AnyImage").exists()

    from anyimage.operators.color_match import SetColorReference, MatchColorReference

    context = texture_context(movie_texture)
    op = Mock()
    assert SetColorReference.execute(op, context) == {"FINISHED"}, op.report.call_args
    bpy.context.scene.frame_set(9)
    assert MatchColorReference.execute(op, context) == {"FINISHED"}, op.report.call_args
    assert movie_texture.image.source not in {"MOVIE", "SEQUENCE"} and movie_texture.image.packed_file
    assert not (tmp_path / "AnyImage").exists()


def test_current_frame_reference_and_mask(empty, tmp_path):
    from anyimage.operators.color_match import SetColorReference
    from anyimage.operators.mask_tool import EditImageAlpha

    bpy.context.scene.frame_set(5)
    settings = SimpleNamespace()
    context = SimpleNamespace(object=empty, scene=SimpleNamespace(anyimage_settings=settings))
    assert SetColorReference.execute(Mock(), context) == {"FINISHED"}
    ref = settings.color_reference
    assert ref != empty.data and ref.packed_file and empty.data.source == "SEQUENCE"
    bpy.context.scene.frame_set(6)
    selection = SimpleNamespace(region_in=lambda alpha: (alpha, .5))
    assert EditImageAlpha._apply_mask(SimpleNamespace(mode="SET"), context, empty, selection) == {"FINISHED"}
    assert empty.data.source not in {"MOVIE", "SEQUENCE"} and empty.data.packed_file
    np.testing.assert_allclose(image_rgba(empty.data)[0, 0] * 255, [104, 0, 87, 64], atol=1)
    assert round(image_rgba(ref)[0, 0, 0] * 255) == 103
    assert not (tmp_path / "AnyImage").exists()


def test_depth_request_freezes_current_frame(empty):
    from anyimage.operators import depth_plane

    bpy.context.scene.frame_set(5)
    op = image_job_state(depth_plane.ConvertToDepthPlane, _source_object=empty, _source_image=empty.data)
    with patch.object(depth_plane, "geometry_job_parameters", return_value={}):
        request = op.request(bpy.context)
    try:
        bpy.context.scene.frame_set(6)
        assert request["output_size"] == (16, 8)
        assert np.load(request["input"])[0, 0, 0] == 103
        assert empty.data.source == "SEQUENCE"
    finally:
        op.cleanup()


def test_unsaved_sequence_match_color_and_world(tmp_path):
    from anyimage.operators.color_match import SetColorReference, MatchColorReference
    from anyimage.operators.convert_to_world import ConvertToWorld

    bpy.ops.wm.read_factory_settings(use_empty=True)
    try:
        for i in (1, 2):
            Image.new("RGBA", (8, 4), (i * 90, 20, 70, 255)).save(tmp_path / f"color.{i:04}.png")
        source = bpy.data.images.load(str(tmp_path / "color.0001.png"))
        source.source = "SEQUENCE"
        obj = bpy.data.objects.new("Current", None)
        obj.empty_display_type = "IMAGE"
        obj.data = source
        bpy.context.collection.objects.link(obj)
        other = obj.copy()
        bpy.context.collection.objects.link(other)
        set_playback(obj, (1, 0, 2, True))
        set_playback(other, (1, 1, 1, True))
        context = SimpleNamespace(object=obj, scene=SimpleNamespace(anyimage_settings=SimpleNamespace()))
        assert not bpy.data.is_saved
        assert SetColorReference.execute(Mock(), context) == {"FINISHED"}
        bpy.context.scene.frame_set(2)
        assert MatchColorReference.poll(context)
        op = Mock()
        assert MatchColorReference.execute(op, context) == {"FINISHED"}, op.report.call_args
        assert obj.data != source and obj.data.packed_file and other.data == source
        assert source.source == "SEQUENCE"
        bpy.context.view_layer.objects.active = other
        assert ConvertToWorld.poll(bpy.context)
        with patch("anyimage.operators.convert_to_world.apply_material_preview"):
            assert ConvertToWorld.execute(op, bpy.context) == {"FINISHED"}, op.report.call_args
        environment = next(n for n in bpy.context.scene.world.node_tree.nodes if n.type == "TEX_ENVIRONMENT")
        assert environment.image.packed_file and environment.image.source != "SEQUENCE"
        assert not (tmp_path / "AnyImage").exists()
    finally:
        bpy.ops.wm.read_factory_settings(use_empty=True)


def test_exr_current_frame(empty, tmp_path):
    from anyimage.common.hdr_image import save_hdr_image
    from anyimage.operators.color_match import SetColorReference

    for number in (1, 2):
        rgba = np.full((4, 8, 4), (number * 2.0, .5, .25, 1), np.float32)
        save_hdr_image(rgba, tmp_path / f"scene.{number:04}.exr")
    empty.data = bpy.data.images.load(str(tmp_path / "scene.0001.exr"))
    empty.data.source = "SEQUENCE"
    set_playback(empty, (76, 0, 2, True))
    bpy.context.scene.frame_set(77)
    settings = SimpleNamespace()
    context = SimpleNamespace(object=empty, scene=SimpleNamespace(anyimage_settings=settings))
    assert SetColorReference.execute(Mock(), context) == {"FINISHED"}
    image = settings.color_reference
    assert image.is_float and image.packed_file
    np.testing.assert_allclose(image_rgba(image)[0, 0], [4, .5, .25, 1], atol=.001)
