import shutil
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import bpy
import numpy as np
from PIL import Image
import pytest

import anyimage
from anyimage.common import animation
from anyimage.common.animation import animation_source, frame_range, sequence_frame
from anyimage.common.color_image import linear_color_rgba, create_material_color_image
from anyimage.common.color_space import srgb_to_linear_rgb
from anyimage.common.image import image_rgba, image_size, image_user_settings, set_playback
from anyimage.common.image_target import object_image_texture
from anyimage.features.plane import ConvertToPlane
from anyimage.features.color_match import MatchColorReference
from anyimage.features.sequences import ExtractFrames
from anyimage.features.clipboard import operators as clipboard_ops
from anyimage.features.upscale import UpscaleImage
from anyimage.features.remove_background import RemoveImageBackground
from blendjob.result import JobResult
from blendjob.server import JobCancelled
from server.jobs import remove_background, upscale
from server.models import onnx_ben2, onnx_upscale
from tests.anyimage.server.support import FakeJobContext
from tests.support.color_reference import create_rgba_image, registered_color_reference
from tests.support.image_texture import (
    capture_frame, finish_steps, image_job_state, next_call, resume_job, texture, texture_context,
)


@pytest.mark.parametrize("offset,duration,expected", [
    (70, 24, (71, 24)), (90, 24, (74, 24)), (-5, 24, (1, 24)),
    (70, 1, (71, 1)), (2, 120, (1, 97)), (0, 0, (1, 97)),
])
def test_frame_range(offset, duration, expected):
    assert frame_range(1, 97, offset, duration) == expected


@pytest.mark.parametrize("extension", ["png", "jpg", "webp", "exr"])
def test_sequence_size_uses_first_file_without_playback(tmp_path, extension):
    path = tmp_path / f"clip0001.{extension}"
    if extension == "exr":
        from anyimage.common.hdr_image import save_hdr_image

        save_hdr_image(np.zeros((5, 11, 4), np.float32), path)
    else:
        Image.new("RGB", (11, 5)).save(path)
    image = SimpleNamespace(source="SEQUENCE", filepath=str(path), library=None, size=(0, 0))
    assert image_size(image) == (11, 5)


def test_sequence_size_rejects_corrupt_frame(tmp_path):
    path = tmp_path / "clip0001.png"
    path.write_bytes(b"broken")
    image = SimpleNamespace(source="SEQUENCE", filepath=str(path), library=None)
    with pytest.raises(ValueError, match="Cannot read the sequence frame"):
        image_size(image)


@pytest.mark.parametrize("source, message", [
    ("MOVIE", "Save the Blender file, then right-click > Extract Frames."),
    ("SEQUENCE", "Save the Blender file first."),
])
@pytest.mark.parametrize("operator", [RemoveImageBackground, UpscaleImage])
def test_unsaved_animation_stops_before_setup_or_submission(source, message, operator):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    job = image_job_state(operator, report=Mock(), execute=Mock())
    with patch("anyimage.common.ai.editable_image", return_value=SimpleNamespace(source=source)), \
            patch("anyimage.common.ai.invoke_ai_setup_if_needed") as setup:
        assert job.invoke(bpy.context, None) == {"CANCELLED"}
    setup.assert_not_called()
    job.execute.assert_not_called()
    job.report.assert_called_once_with({"WARNING"}, message)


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
    with patch(f"{operator.__module__}.model_job_parameters", side_effect=lambda model: {"model": model}):
        job.steps = job.run(context or bpy.context)
        job.parameters = next_call(job.steps).parameters
    return job


def remove(edit, directory):
    context = FakeJobContext(directory, "remove_background")
    with patch.object(onnx_ben2, "infer_alpha", side_effect=lambda _, image: np.full(image.size[::-1], .4, np.float32)):
        value = remove_background(context, dict(edit.parameters, model="BEN2_BASE", device="cpu"))
    return JobResult(directory.name, directory, value)


@pytest.mark.parametrize("existing", [False, True])
def test_cancel_sequence_save(empty, tmp_path, existing):
    from anyimage.features import remove_background as background_op

    original = empty.data
    original.name = "Cancel"
    edit = sequence_job()
    steps = resume_job(edit.steps, remove(edit, tmp_path / "job"))
    directory = tmp_path / "AnyImage/Cancel_removebg"
    first = directory / "frame.1002.png"
    if existing:
        directory.mkdir(parents=True)
        first.write_bytes(b"old")
    with patch.object(background_op, "push_edit_undo") as undo:
        assert next(steps)[0] == 1 / 3
        pending = directory.with_name(directory.name + ".001") if existing else directory
        assert (pending / first.name).is_file()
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
    steps = resume_job(edit.steps, remove(edit, tmp_path / "job"))
    next(steps)
    bpy.ops.wm.save_as_mainfile(filepath=str(tmp_path / "other.blend"))
    with pytest.raises(RuntimeError, match="project path changed"):
        finish_steps(steps)
    assert not list((tmp_path / "AnyImage").iterdir())
    assert empty.data.filepath.endswith("clip1001.png")


def test_sequence_versions_preserve_existing_files(empty, tmp_path):
    empty.data.name = "ImageA"
    directory = tmp_path / "AnyImage/ImageA_removebg"
    directory.mkdir(parents=True)
    first = directory / "frame.1002.png"
    first.write_bytes(b"old")
    (directory / "notes.txt").touch()
    edit = sequence_job()
    finish_steps(resume_job(edit.steps, remove(edit, tmp_path / "job")))
    version = directory.with_name("ImageA_removebg.001")
    assert Path(bpy.path.abspath(empty.data.filepath)).resolve() == version / first.name
    before = {p: p.read_bytes() for p in version.glob("*.png")}
    assert len(before) == 3

    set_playback(empty, (4, 1002, 1, True))
    edit = sequence_job()
    finish_steps(resume_job(edit.steps, remove(edit, tmp_path / "repeat")))
    latest = directory.with_name("ImageA_removebg.002")
    assert Path(bpy.path.abspath(empty.data.filepath)).resolve() == latest / "frame.1003.png"
    assert first.read_bytes() == b"old"
    assert (directory / "notes.txt").exists()
    assert {p: p.read_bytes() for p in version.glob("*.png")} == before


def test_remove_background_api_keeps_sequence_timing(empty, tmp_path, monkeypatch):
    def predict(name, parameters):
        assert name == "remove_background"
        yield .5, "Processing"
        return remove(SimpleNamespace(parameters=parameters), tmp_path / "job")

    monkeypatch.setattr("anyimage.features.remove_background.model_job_parameters", lambda model: {})
    monkeypatch.setattr(anyimage.runtime, "call", predict)
    monkeypatch.setattr(anyimage.runtime, "_ensure_timer", Mock())
    bpy.context.view_layer.objects.active = None
    timing = image_user_settings(empty)
    assert anyimage.remove_background(empty).wait() == empty
    assert empty.data.source == "SEQUENCE" and image_user_settings(empty) == timing
    assert empty.use_empty_image_alpha
    assert len(list((tmp_path / "AnyImage/clip_removebg").glob("*.png"))) == 3


def test_sequence_chain(empty, tmp_path):
    bpy.context.scene.view_settings.view_transform = "Standard"
    source = empty.data
    source.use_fake_user = True
    original_name = source.name
    bpy.context.scene.frame_set(4)
    user = empty.evaluated_get(bpy.context.evaluated_depsgraph_get()).image_user
    assert source.filepath_from_user(image_user=user).endswith("1002.png")
    edit = sequence_job()
    assert [Path(path).name for path in edit.parameters["inputs"]] == ["clip1002.png", "clip1003.png", "clip1004.png"]
    result = remove(edit, tmp_path / "job")
    # The output must keep the colors seen during inference, even if the source changes.
    Image.new("RGBA", (16, 8)).save(tmp_path / "clip1003.png")
    finish_steps(resume_job(edit.steps, result))
    assert empty.data == source and empty.data.source == "SEQUENCE"
    assert image_user_settings(empty) == (4, 1001, 3, True)
    assert empty.use_empty_image_alpha
    project = bpy.data.filepath
    assert Path(bpy.path.abspath(empty.data.filepath)).resolve() == tmp_path / "AnyImage/clip_removebg/frame.1002.png"
    assert result.value == {"rgba": "rgba.npy"}
    assert np.load(result.file("rgba")).shape == (3, 8, 16, 4)
    result.file("rgba").unlink()
    empty.use_empty_image_alpha = False
    edit = sequence_job(UpscaleImage)
    context = FakeJobContext(tmp_path / "job2", "upscale_image")
    with patch.object(onnx_upscale, "infer", side_effect=lambda _, image, **kw: image.convert("RGB")):
        value = upscale(context, dict(inputs=edit.parameters["inputs"], model="HAT_GAN_X4_SHARPER",
                                          device="cpu"))
    assert value == {"upscale": "upscale.npy"}
    finish_steps(resume_job(edit.steps, JobResult("job2", context.directory, value)))
    assert not empty.use_empty_image_alpha
    assert empty.data == source and source.use_fake_user and source.name == original_name
    assert empty.data.filepath.startswith("//AnyImage")
    assert image_job_state(ConvertToPlane, report=Mock()).execute(bpy.context) == {"FINISHED"}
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
    assert image_job_state(ConvertToPlane, report=Mock()).execute(bpy.context) == {"FINISHED"}
    plane = bpy.context.object
    other = plane.copy()
    bpy.context.collection.objects.link(other)
    node = object_image_texture(plane)
    assert node.image != original and node.image.filepath != original.filepath
    assert node.image.name.endswith("_color.exr")
    assert image_user_settings(node) == (4, 1001, 3, True)
    edit = sequence_job()
    finish_steps(resume_job(edit.steps, remove(edit, tmp_path / "job")))
    assert plane.active_material != other.active_material
    assert image_user_settings(object_image_texture(plane)) == (4, 1001, 3, True)
    assert image_user_settings(object_image_texture(other)) == (4, 1001, 3, True)


def test_missing_frame_and_stale_result(empty, tmp_path):
    edit = sequence_job()
    result = remove(edit, tmp_path / "job")
    empty.image_user.frame_offset += 1
    with pytest.raises(RuntimeError, match="Offset changed from 1001 to 1002"):
        finish_steps(resume_job(edit.steps, result))
    assert not list(result.directory.glob("*.png"))
    (tmp_path / "clip1003.png").unlink()
    with pytest.raises(FileNotFoundError):
        remove(sequence_job(), tmp_path / "broken")
    assert not (tmp_path / "broken/rgba.npy").exists()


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
        monkeypatch.setattr(f"anyimage.features.{module}.model_job_parameters", lambda _: {})
    limit = "anyimage.features.upscale.configured_max_ai_input_size"
    monkeypatch.setattr(limit, lambda _: width)
    job = image_job_state(UpscaleImage)
    with pytest.raises(ValueError, match="Maximum AI Input Size"):
        next_call(job.run(context)).parameters
    if fixture == "movie_texture":
        assert image_job_state(ExtractFrames, report=Mock()).execute(context) == {"FINISHED"}
    background = image_job_state(RemoveImageBackground)
    parameters = next_call(background.run(context)).parameters
    assert "max_input_size" not in parameters
    assert "media" not in parameters and "alpha_mode" not in parameters
    monkeypatch.setattr(limit, lambda _: width + 1)
    parameters = next_call(job.run(context)).parameters
    assert "max_input_size" not in parameters
    assert len(parameters["inputs"]) == 3


@pytest.mark.parametrize("source", ["MOVIE", "SEQUENCE", "FILE"])
def test_extract_frames_menu(source):
    from anyimage.ai_ui import ImageMenu
    from anyimage.menus import ImageMenuLite

    image = SimpleNamespace(source=source, size=(16, 9), is_editable=True, get={}.get)
    obj = SimpleNamespace(type="EMPTY", empty_display_type="IMAGE", data=image)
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


def test_movie_texture_and_mesh_menus_offer_extraction(movie_texture):
    from anyimage.ai_ui import ObjectMenu, TextureNodeMenu
    from anyimage.menus import ObjectMenuLite, TextureNodeMenuLite

    node_context = texture_context(movie_texture)
    mesh = SimpleNamespace(type="MESH", active_material=node_context.space_data.id, get={"o_image_object": True}.get)
    with patch("anyimage.ai_ui.draw_ai_setup", return_value=True):
        for context, menus in (
            (node_context, (TextureNodeMenu, TextureNodeMenuLite)),
            (SimpleNamespace(object=mesh), (ObjectMenu, ObjectMenuLite)),
        ):
            for menu in menus:
                layout = Mock()
                menu.draw(SimpleNamespace(layout=layout), context)
                assert layout.operator_context == "INVOKE_DEFAULT"
                assert [item.args[0] for item in layout.operator.call_args_list].count(ExtractFrames.bl_idname) == 1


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
    operator = image_job_state(ExtractFrames, report=Mock())
    steps = operator.run(context)
    assert next(steps)[0] == 1 / 3
    clip.select_set(False)
    other.select_set(True)
    bpy.context.view_layer.objects.active = other
    bpy.context.view_layer.update()
    context.object = bpy.context.object
    assert [progress for progress, _ in steps] == [2 / 3, 1]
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
    media = animation_source(obj.data, obj)
    old = tmp_path / "AnyImage" / media["name"] / "frame.9999.png"
    if existing:
        old.parent.mkdir(parents=True)
        old.write_bytes(b"old")
    for cancel in (True, False):
        frames = image_job_state(ExtractFrames).run(bpy.context)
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
    assert image_job_state(ExtractFrames, report=Mock()).execute(bpy.context) == {"CANCELLED"}


@pytest.mark.parametrize("movie_first", [False, True])
def test_remove_background_on_plane_and_movie(movie_texture, tmp_path, movie_first):
    movie = active_reference("Movie", movie_texture.image)
    set_playback(movie, (7, 5, 3, False))
    source = active_reference("Plane", movie.data)
    set_playback(source, (7, 5, 3, False))
    assert image_job_state(ExtractFrames, report=Mock()).execute(bpy.context) == {"FINISHED"}
    assert image_job_state(ConvertToPlane, report=Mock()).execute(bpy.context) == {"FINISHED"}
    plane = bpy.context.object
    node = object_image_texture(plane)
    jobs = []
    if not movie_first:
        jobs.append(sequence_job())
    bpy.context.view_layer.objects.active = movie
    assert image_job_state(ExtractFrames, report=Mock()).execute(bpy.context) == {"FINISHED"}
    movie_job = sequence_job()
    if movie_first:
        bpy.context.view_layer.objects.active = plane
        jobs.append(sequence_job())
    jobs.append(movie_job)
    assert bpy.context.object == (plane if movie_first else movie)
    for index, job in enumerate(reversed(jobs) if movie_first else jobs):
        finish_steps(resume_job(job.steps, remove(job, tmp_path / f"job{index}")))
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
    assert image_job_state(ExtractFrames, report=Mock()).execute(bpy.context) == {"FINISHED"}
    assert image_job_state(ConvertToPlane, report=Mock()).execute(bpy.context) == {"FINISHED"}
    node = object_image_texture(bpy.context.object)
    assert node.image.source == "SEQUENCE" and node.image != texture.image
    assert node.image.colorspace_settings.name == "Linear Rec.709"
    assert node.image.filepath.endswith("frame.0006.exr")
    assert image_user_settings(node) == (7, 5, 3, True)
    assert node.image_user.use_auto_refresh
    assert image_user_settings(texture) == (7, 5, 3, False)
    context = texture_context(texture)
    assert ExtractFrames.poll(context)
    assert image_job_state(ExtractFrames, report=Mock()).execute(context) == {"FINISHED"}
    edit = sequence_job(context=context)
    assert not texture.image.is_dirty
    extracted = Path(edit.parameters["inputs"][0])
    assert extracted.parent == tmp_path / "AnyImage/movie.001"
    result = remove(edit, tmp_path / "job")
    finish_steps(resume_job(edit.steps, result))
    assert extracted.is_file()
    assert texture.image == original and original.source == "SEQUENCE"
    assert image_user_settings(texture) == (7, 5, 3, True)
    for i in range(1, 4):
        with Image.open(tmp_path / "AnyImage/movie_removebg" / f"frame.{i + 5:04}.png") as image:
            assert abs(image.getpixel((0, 0))[0] - (i + 4) * 20) < 5


@pytest.mark.parametrize("operation", [RemoveImageBackground, UpscaleImage, ConvertToPlane, MatchColorReference])
def test_movie_batch_reports_extraction_without_starting_it(movie_texture, operation, tmp_path):
    owner = active_reference("Movie", movie_texture.image)
    job = image_job_state(operation, report=Mock(), execute=Mock())
    with patch("anyimage.common.animation.bpy.ops") as ops:
        assert job.invoke(bpy.context, None) == {"CANCELLED"}
        ops.anyimage.extract_frames.assert_not_called()
    job.report.assert_called_once_with({"WARNING"}, "Right-click > Extract Frames first.")
    job.execute.assert_not_called()
    assert owner.data.source == "MOVIE" and not (tmp_path / "AnyImage").exists()


def test_extract_frames_only_requires_saved_project(movie_texture):
    context = texture_context(movie_texture)
    extract = image_job_state(ExtractFrames, report=Mock(), execute=Mock(return_value={"RUNNING_MODAL"}))
    with patch.object(animation, "bpy", data=SimpleNamespace(is_saved=False)):
        assert extract.invoke(context, None) == {"CANCELLED"}
    extract.report.assert_called_once_with({"WARNING"}, "Save the Blender file first.")
    extract.execute.assert_not_called()
    assert extract.invoke(context, None) == {"RUNNING_MODAL"}
    extract.execute.assert_called_once_with(context)


def test_frame_tool_reports_selected_movies_only_after_valid_drag(movie_texture, tmp_path):
    from anyimage.features.frame import operators as frame

    clip = active_reference("First", movie_texture.image)
    path = tmp_path / "clip0001.png"
    Image.new("RGBA", (4, 4)).save(path)
    sequence = active_reference("Sequence", bpy.data.images.load(str(path)))
    sequence.data.source = "SEQUENCE"
    for obj in (clip, sequence):
        obj.select_set(True)
    start = SimpleNamespace(mouse_region_x=0, mouse_region_y=0)
    report = Mock()
    with (
        patch.object(frame, "set_tool_status"),
        patch.object(frame, "start_tool_overlay", return_value={"RUNNING_MODAL"}),
        patch.object(frame, "finish_tool_overlay"),
        patch("anyimage.common.animation.bpy.ops") as ops,
    ):
        def drag(event):
            tool = image_job_state(frame.FrameImages, report=report)
            assert tool.invoke(bpy.context, start) == {"RUNNING_MODAL"}
            report.assert_not_called()
            assert tool.modal(bpy.context, event) == {"CANCELLED"}

        drag(SimpleNamespace(type="ESC", value="PRESS"))
        drag(SimpleNamespace(type="LEFTMOUSE", value="RELEASE", mouse_region_x=1, mouse_region_y=1))
        drag(SimpleNamespace(type="LEFTMOUSE", value="RELEASE", mouse_region_x=20, mouse_region_y=20))
        report.assert_called_once_with({"WARNING"}, "Right-click > Extract Frames first.")
        ops.anyimage.composite_frame.assert_not_called()
        ops.anyimage.extract_frames.assert_not_called()
    assert not (tmp_path / "AnyImage").exists()


def test_sequence_undo_redo_and_parallel_result(empty, tmp_path):
    bpy.ops.ed.undo_push(message="Before sequence")
    edit = sequence_job()
    stale = sequence_job()
    result = remove(edit, tmp_path / "job")
    other = remove(stale, tmp_path / "other")
    finish_steps(resume_job(edit.steps, result))
    with pytest.raises(RuntimeError, match="changed"):
        finish_steps(resume_job(stale.steps, other))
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
        remove_background(context, dict(edit.parameters, model="BEN2_BASE", device="cpu"))
    assert not (context.directory / "rgba.npy").exists()


@pytest.mark.parametrize("existing", [False, True])
def test_failed_write_releases_partial_frames(empty, tmp_path, existing):
    first = tmp_path / "AnyImage/clip_removebg/frame.1002.png"
    if existing:
        first.parent.mkdir(parents=True)
        first.write_bytes(b"old")
    edit = sequence_job()
    result = remove(edit, tmp_path / "job")
    original = animation.save_color_png

    def save(frame, path):
        if path.name == "frame.1003.png":
            raise OSError("disk full")
        original(frame, path)

    with patch.object(animation, "save_color_png", save), pytest.raises(OSError):
        finish_steps(resume_job(edit.steps, result))
    if existing:
        assert list(first.parent.iterdir()) == [first] and first.read_bytes() == b"old"
    else:
        assert not first.parent.exists()
    assert empty.data.filepath.endswith("clip1001.png")


def test_sequence_starts_at_scene_frame_76(empty, tmp_path):
    bpy.context.scene.frame_set(76)
    set_playback(empty, (76, 1001, 2, False))
    edit = sequence_job()
    finish_steps(resume_job(edit.steps, remove(edit, tmp_path / "job")))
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
    finish_steps(resume_job(edit.steps, result))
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
            finish_steps(resume_job(edit.steps, result))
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
    still = bpy.data.images.load(str(tmp_path / "clip1003.png"), check_existing=False)
    color = create_material_color_image(still, linear=True)
    assert color.packed_file and color.colorspace_settings.name == "Linear Rec.709"
    expected = image_rgba(color)
    steps = image_job_state(ConvertToPlane, report=Mock()).run(bpy.context)
    next(steps)
    bpy.context.scene.view_settings.view_transform = "Standard" if view == "AgX" else "AgX"
    list(steps)
    node = object_image_texture(bpy.context.object)
    assert image_user_settings(node) == (4, 1001, 3, True)
    assert not node.image.packed_file and node.image.colorspace_settings.name == "Linear Rec.709"
    with sequence_frame(animation_source(node.image, node), 1) as second:
        np.testing.assert_array_equal(image_rgba(second), expected)


@pytest.mark.parametrize("media", ["empty", "movie_texture"])
def test_convert_to_plane_keeps_new_selection(request, media):
    item = request.getfixturevalue(media)
    if media == "movie_texture":
        item = active_reference("Video", item.image)
        set_playback(item, (7, 5, 3, False))
        assert image_job_state(ExtractFrames, report=Mock()).execute(bpy.context) == {"FINISHED"}
    name = item.name
    item.select_set(True)
    context = SimpleNamespace(object=item, window=None, window_manager=Mock(), scene=bpy.context.scene,
                              collection=bpy.context.collection, view_layer=bpy.context.view_layer)
    operator = image_job_state(ConvertToPlane, report=Mock())
    steps = operator.run(context)
    assert next(steps)[0] == 1 / 3
    item.select_set(False)
    image = bpy.data.images.new("Still", 4, 4)
    other = active_reference("Other", image)
    other.select_set(True)
    bpy.context.view_layer.update()
    assert other.select_get()
    context.object = other
    context.selected_objects = [other]
    assert [progress for progress, _ in steps] == [2 / 3, 1]
    plane = bpy.data.objects[name]
    assert object_image_texture(plane).image.source == "SEQUENCE"
    assert bpy.context.object == other and other.data == image
    bpy.context.view_layer.update()
    assert other.select_get()
    assert not plane.select_get()


@pytest.mark.parametrize("outcome", ["finish", "cancel", "error", "changed", "refresh", "alpha", "space", "replaced"])
def test_plane_progress(empty, tmp_path, outcome):
    from anyimage.features import plane

    context = SimpleNamespace(object=empty, window=None, window_manager=Mock(), scene=bpy.context.scene,
                              collection=bpy.context.collection, selected_objects=[], view_layer=bpy.context.view_layer)
    operator = image_job_state(ConvertToPlane, report=Mock())
    source = empty.data
    before = set(bpy.data.images)
    steps = operator.run(context)
    assert next(steps) == (1 / 3, "Converting to Plane 1/3")
    directory, = (tmp_path / "AnyImage").iterdir()
    assert len(list(directory.glob("*.exr"))) == 1 and empty.data == source
    if outcome == "cancel":
        steps.close()
    elif outcome == "error":
        (tmp_path / "clip1003.png").unlink()
        with pytest.raises(ValueError, match="Cannot read frame"):
            next(steps)
    else:
        for count in (2, 3):
            assert next(steps)[0] == count / 3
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
            with pytest.raises((ValueError, RuntimeError), match="changed"):
                next(steps)
        else:
            with patch.object(plane, "apply_material_preview"):
                assert list(steps) == []
            assert object_image_texture(bpy.context.object).image.source == "SEQUENCE"
    if outcome != "finish":
        assert not directory.exists() and empty.data == source
        assert set(bpy.data.images) == before


@pytest.fixture
def linear_sequence(empty, tmp_path):
    from anyimage.common.hdr_image import save_hdr_image

    for index, peak in enumerate((2.0, 7.0)):
        pixels = np.full((8, 16, 4), (peak, .25, -.02, .5), np.float32)
        pixels[0, 0] = (.12, .18, .32, 1)
        save_hdr_image(pixels, tmp_path / f"linear.{index + 1:04}.exr")
    first = str(tmp_path / "linear.0001.exr")
    empty.data = bpy.data.images.load(first, check_existing=False)
    empty.data.source = "SEQUENCE"
    set_playback(empty, (76, 0, 2, True))
    return empty


@pytest.mark.parametrize("operator", [RemoveImageBackground, UpscaleImage])
def test_cancel_pending_linear_edit_releases_inputs(linear_sequence, operator):
    original = linear_sequence.data
    edit = sequence_job(operator)
    paths = [Path(path) for path in edit.parameters["inputs"]]
    assert len(paths) == 2 and all(path.is_file() for path in paths)
    edit.steps.close()
    assert not paths[0].parent.exists()
    assert linear_sequence.data == original
    assert image_user_settings(linear_sequence) == (76, 0, 2, True)


@pytest.mark.parametrize("operator", [RemoveImageBackground, UpscaleImage])
def test_linear_sequence_matches_still_ai(linear_sequence, tmp_path, operator, monkeypatch):
    from anyimage.features import remove_background as background_op, upscale as upscale_op

    empty = linear_sequence
    background = operator == RemoveImageBackground
    module = background_op if background else upscale_op
    server = remove_background if background else upscale
    model = "BEN2_BASE" if background else "HAT_GAN_X4_SHARPER"
    monkeypatch.setattr(module, "model_job_parameters", lambda _: dict(model=model, device="cpu"))
    monkeypatch.setattr(onnx_ben2, "infer_alpha", lambda *_: np.full((8, 16), .4, np.float32))
    monkeypatch.setattr(onnx_upscale, "infer", lambda _, rgb, **kw: rgb)
    job = image_job_state(operator)
    steps = job.steps = job.run(bpy.context)
    assert next(steps)[0] == 0.5
    other_image = bpy.data.images.new("Other", 4, 4)
    other = active_reference("Other", other_image)
    call = next_call(steps)
    parameters = call.parameters
    try:
        context = FakeJobContext(tmp_path / "animated", call.name)
        snapshots = [np.load(path) for path in parameters["inputs"]]
        value = server(context, parameters)
        result = JobResult("animated", context.directory, value)
        steps = resume_job(job.steps, result)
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
                single_steps = single.run(bpy.context)
                request = next_call(single_steps).parameters
                np.testing.assert_array_equal(np.load(request["inputs"][0]), snapshots[index])
                context = FakeJobContext(tmp_path / f"single{index}", call.name)
                value = server(context, request)
                list(resume_job(single_steps, JobResult("still", context.directory, value)))
                with sequence_frame(output, index) as frame:
                    np.testing.assert_allclose(image_rgba(frame), image_rgba(still.data), atol=1e-5)
                    assert image_rgba(frame)[-1, -1, 0] > .7
            finally:
                single_steps.close()
            assert not Path(request["inputs"][0]).parent.exists()
            still.data.reload()
            assert still.data.packed_file
    finally:
        job.steps.close()
    assert not Path(parameters["inputs"][0]).parent.exists()


def test_plane_sequence_failure_cleans_up(empty, tmp_path):
    original = empty.data
    (tmp_path / "clip1003.png").unlink()
    before = set(bpy.data.images)
    operator = image_job_state(ConvertToPlane, report=Mock())
    assert operator.execute(bpy.context) == {"CANCELLED"}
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
        operator = image_job_state(ConvertToPlane, report=Mock())
        assert operator.invoke(bpy.context, None) == {"CANCELLED"}
        operator.report.assert_called_once_with({"WARNING"}, "Save the Blender file first.")
        assert operator.execute(bpy.context) == {"CANCELLED"}
        operator.report.assert_called_with({"ERROR"}, "Save the Blender file first.")
        assert owner.data == source
    finally:
        bpy.ops.wm.read_factory_settings(use_empty=True)


def test_invalid_second_mask_keeps_source(linear_sequence, tmp_path):
    job = sequence_job()
    result = remove(job, tmp_path / "job")
    masks = np.load(result.file("alpha"))
    masks[1, 0, 0] = np.nan
    np.save(result.file("alpha"), masks)
    with pytest.raises(RuntimeError, match="Invalid background alpha"):
        finish_steps(resume_job(job.steps, result))
    assert not (tmp_path / "AnyImage/linear_removebg").exists()
    assert linear_sequence.data.filepath.endswith("linear.0001.exr")


@pytest.mark.parametrize("shape,dtype", [
    ((2, 8, 16, 4), np.uint8), ((3, 8, 15, 4), np.uint8), ((3, 8, 16, 3), np.uint8), ((3, 8, 16, 4), np.float32),
])
def test_invalid_background_sequence_keeps_source(empty, tmp_path, shape, dtype):
    job = sequence_job()
    np.save(tmp_path / "rgba.npy", np.zeros(shape, dtype))
    with pytest.raises(RuntimeError, match="sequence result|background RGBA result"):
        finish_steps(resume_job(job.steps, JobResult("bad", tmp_path, {"rgba": "rgba.npy"})))
    assert not (tmp_path / "AnyImage/clip_removebg").exists()
    assert empty.data.filepath.endswith("clip1001.png")


@pytest.mark.parametrize("shape", [(2, 16, 32, 4), (3, 16, 31, 4), (3, 16, 32, 3)])
def test_invalid_upscale_sequence(empty, tmp_path, shape):
    edit = sequence_job(UpscaleImage)
    np.save(tmp_path / "upscale.npy", np.zeros(shape, np.uint8))
    with pytest.raises((RuntimeError, ValueError), match="sequence result|upscale result"):
        finish_steps(resume_job(edit.steps, JobResult("bad", tmp_path, {"upscale": "upscale.npy"})))
    assert empty.data.filepath.endswith("clip1001.png")
    assert not (tmp_path / "AnyImage/clip_upscale").exists()


@pytest.mark.parametrize("mode", ["STRAIGHT", "NONE", "PREMUL"])
def test_direct_sequence_alpha_mode(empty, tmp_path, mode):
    empty.data.alpha_mode = mode
    job = sequence_job()
    parameters = job.parameters
    assert parameters.get("alpha_mode", "STRAIGHT") == mode
    assert ("alpha_mode" in parameters) == (mode != "STRAIGHT")
    if mode == "PREMUL":
        with pytest.raises(ValueError, match="straight alpha"):
            remove(job, tmp_path / "job")
    else:
        result = remove(job, tmp_path / "job")
        rgba = np.load(result.file("rgba"))
        assert rgba[0, 0, 0, 3] == (102 if mode == "NONE" else 51)


@pytest.mark.parametrize("scene_frame,red", [(3, 104), (4, 102), (5, 103), (7, 102)])
def test_current_sequence_frame(empty, tmp_path, scene_frame, red):
    bpy.context.scene.frame_set(scene_frame)
    before = set(bpy.data.images)
    target, rgba = capture_frame(bpy.context)
    assert round(rgba[0, 0, 0] * 255) == red
    assert target.image == empty.data and empty.data.source == "SEQUENCE"
    assert set(bpy.data.images) == before and not (tmp_path / "AnyImage").exists()


def test_current_movie_frame(movie_texture, tmp_path):
    from anyimage.features.color_match import SetColorReference

    bpy.context.scene.frame_set(8)
    before = set(bpy.data.images)
    context = texture_context(movie_texture)
    target, rgba = capture_frame(context)
    assert abs(rgba[0, 0, 0] * 255 - 120) < 5
    assert target.image == movie_texture.image and target.image.source == "MOVIE"
    assert set(bpy.data.images) == before and not (tmp_path / "AnyImage").exists()

    assert SetColorReference.poll(context)
    assert SetColorReference.execute(Mock(), context) == {"FINISHED"}
    reference = context.scene.anyimage_settings.color_reference
    bpy.context.scene.frame_set(9)
    assert reference.source not in {"MOVIE", "SEQUENCE"} and reference.packed_file
    np.testing.assert_allclose(image_rgba(reference), rgba, atol=1 / 255)
    assert set(bpy.data.images) == before | {reference}
    assert movie_texture.image == target.image and image_user_settings(movie_texture) == (7, 5, 3, False)
    assert not (tmp_path / "AnyImage").exists()


def test_api_extract_and_match_movie_node(movie_texture, registered_color_reference, request):
    request.addfinalizer(anyimage.runtime.disable)
    bpy.context.scene.frame_set(8)
    assert anyimage.set_color_reference(movie_texture) == movie_texture
    snapshot = bpy.context.scene.anyimage_settings.color_reference
    assert snapshot.packed_file and snapshot.source not in {"MOVIE", "SEQUENCE"}
    assert anyimage.match_color_reference(movie_texture).state == "failed"
    movie_texture.id_data.nodes.active = None
    assert anyimage.extract_frames(movie_texture).wait() == movie_texture
    assert movie_texture.image.source == "SEQUENCE"
    assert image_user_settings(movie_texture) == (7, 5, 3, True)
    extracted = movie_texture.image.filepath
    assert anyimage.extract_frames(movie_texture).state == "failed"
    reference = create_rgba_image("Warm", np.full((4, 4, 4), (.8, .2, .1, 1)))
    owner = active_reference("Reference", reference)
    assert anyimage.set_color_reference(owner) == owner
    assert anyimage.match_color_reference(movie_texture, color=1, lightness=.4).wait() == movie_texture
    assert movie_texture.image.filepath != extracted and bpy.context.object == owner
    assert image_user_settings(movie_texture) == (7, 5, 3, True)
    source = animation_source(movie_texture.image, movie_texture)
    for index in range(source["count"]):
        with sequence_frame(source, index) as frame:
            red, green, _, alpha = image_rgba(frame)[0, 0]
            assert red > green and alpha == 1


@pytest.mark.parametrize("media", ["movie_texture", "linear_sequence"])
def test_match_color_batch(request, media, registered_color_reference, tmp_path):
    from anyimage.features.color_match import MatchColorSequence

    owner = request.getfixturevalue(media)
    movie = media == "movie_texture"
    if movie:
        owner = active_reference("Clip", owner.image)
        set_playback(owner, (7, 5, 3, False))
        assert image_job_state(ExtractFrames, report=Mock()).execute(bpy.context) == {"FINISHED"}
    original = owner.data
    reference = create_rgba_image("Reference", np.full((4, 4, 4), (.8, .2, .1, 1)))
    bpy.context.scene.anyimage_settings.color_reference = reference
    images = set(bpy.data.images)
    identity_mapping = "[[[0,0,0]], [[0,0]], [0], [0]]"
    steps = MatchColorSequence.run(SimpleNamespace(mapping=identity_mapping, color=.5, lightness=0), bpy.context)
    assert next(steps)[0] == (1 / 3 if movie else .5)
    steps.close()
    assert owner.data == original and set(bpy.data.images) == images
    assert not list((tmp_path / "AnyImage").glob("*_match*"))

    original_path = original.filepath
    bpy.ops.ed.undo_push(message="Before color match")
    assert bpy.ops.anyimage.match_color_reference("EXEC_DEFAULT", True) == {"FINISHED"}
    assert owner.data.source == "SEQUENCE"
    assert image_user_settings(owner) == ((7, 5, 3, True) if movie else (76, 0, 2, True))
    source = animation_source(owner.data, owner)
    assert Path(source["path"]).suffix == (".png" if movie else ".exr")
    for index in range(source["count"]):
        with sequence_frame(source, index) as frame:
            pixels = image_rgba(frame)
            if movie:
                assert pixels[0, 0, 0] > pixels[0, 0, 1]
            else:
                assert pixels[1, 1, 0] > 1
                np.testing.assert_allclose(pixels[1, 1, 3], .5)
    result_path = owner.data.filepath
    assert bpy.ops.ed.undo() == {"FINISHED"}
    assert bpy.data.objects["Clip"].data.filepath == original_path
    assert bpy.ops.ed.redo() == {"FINISHED"}
    assert bpy.data.objects["Clip"].data.filepath == result_path


def test_current_frame_reference_and_mask(empty, tmp_path):
    from anyimage.features.color_match import SetColorReference
    from anyimage.features.mask import EditImageAlpha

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
    from anyimage.features import depth_plane

    bpy.context.scene.frame_set(5)
    op = image_job_state(depth_plane.ConvertToDepthPlane)
    with patch.object(depth_plane, "geometry_job_parameters", return_value={}):
        steps = op.run(bpy.context)
        request = next_call(steps).parameters
    try:
        bpy.context.scene.frame_set(6)
        assert request["output_size"] == (16, 8)
        assert np.load(request["input"])[0, 0, 0] == 103
        assert empty.data.source == "SEQUENCE"
    finally:
        steps.close()


def test_unsaved_sequence_match_color_and_world(tmp_path):
    from anyimage.features.color_match import SetColorReference, MatchColorReference
    from anyimage.features.world import ConvertToWorld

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
        assert MatchColorReference.invoke(op, context, None) == {"CANCELLED"}
        assert MatchColorReference.execute(op, context) == {"CANCELLED"}
        op.report.assert_called_with({"WARNING"}, "Save the Blender file first.")
        assert obj.data == other.data == source
        assert source.source == "SEQUENCE"
        bpy.context.view_layer.objects.active = other
        assert ConvertToWorld.poll(bpy.context)
        with patch("anyimage.features.world.apply_material_preview"):
            assert ConvertToWorld.execute(op, bpy.context) == {"FINISHED"}, op.report.call_args
        environment = next(n for n in bpy.context.scene.world.node_tree.nodes if n.type == "TEX_ENVIRONMENT")
        assert environment.image.packed_file and environment.image.source != "SEQUENCE"
        assert not (tmp_path / "AnyImage").exists()
    finally:
        bpy.ops.wm.read_factory_settings(use_empty=True)


def test_exr_current_frame(empty, tmp_path):
    from anyimage.common.hdr_image import save_hdr_image
    from anyimage.features.color_match import SetColorReference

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
