from types import SimpleNamespace
from unittest.mock import Mock

import anyimage
import bpy
import pytest
from PIL import Image

from anyimage.common.animation import sequence_output
from anyimage.features.sequences import CleanUnusedSequences


@pytest.fixture
def project(tmp_path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    project = tmp_path / "project.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(project))
    yield project
    bpy.ops.wm.read_factory_settings(use_empty=True)


def output(project, name):
    source = dict(project=str(project), name=name, start=1, count=2)
    with sequence_output(source, extension="png") as paths:
        for path in paths:
            Image.new("RGBA", (2, 2), "red").save(path)
        return paths[0]


def test_cleanup_uses_current_references_only(project):
    unused = output(project, "unused")
    other = output(project.with_name("other.blend"), "other")
    (other.parent / ".anyimage").write_text("other.blend\nframe.0001.png\nframe.0002.png")
    mixed = output(project, "mixed")
    (mixed.parent / "notes.txt").touch()
    outside = project.parent / unused.name
    outside.touch()
    current = output(project, "current")
    bpy.data.images.load(str(current))
    operator = SimpleNamespace(report=Mock(), layout=Mock())
    manager = Mock()
    manager.invoke_props_dialog.return_value = {"RUNNING_MODAL"}
    context = SimpleNamespace(window_manager=manager)
    assert CleanUnusedSequences.invoke(operator, context, None) == {"RUNNING_MODAL"}
    assert set(operator._unused) == {unused.parent, other.parent}
    assert sum(operator._unused[unused.parent].values()) == 2 * unused.stat().st_size
    CleanUnusedSequences.draw(operator, context)
    assert unused.exists()
    assert CleanUnusedSequences.execute(operator, context) == {"FINISHED"}
    assert not unused.parent.exists() and not other.parent.exists()
    assert all(path.exists() for path in (mixed, current, outside))


def test_output_is_only_eligible_after_writing_finishes(project):
    source = dict(project=str(project), name="clip", start=1, count=2)
    with sequence_output(source, extension="exr") as paths:
        for path in paths:
            path.touch()
            assert not anyimage.unused_sequences()
    assert set(paths[0].parent.iterdir()) == set(paths)
    assert set(anyimage.unused_sequences()) == {paths[0].parent}


@pytest.mark.parametrize("kind", ["image", "strip"])
def test_new_reference_invalidates_cleanup_confirmation(project, kind):
    frame = output(project, "clip")
    operator = SimpleNamespace(report=Mock(), _unused=anyimage.unused_sequences())
    assert set(operator._unused) == {frame.parent}
    second = frame.with_name("frame.0002.png")
    if kind == "image":
        image = bpy.data.images.load(str(second))
        image.filepath_raw = bpy.path.relpath(str(second))
    else:
        editor = bpy.context.scene.sequence_editor_create()
        editor.strips.new_image("Clip", str(second), 1, 1)
    assert not anyimage.unused_sequences()
    assert CleanUnusedSequences.execute(operator, bpy.context) == {"CANCELLED"}
    assert frame.exists() and second.exists()


def test_cleanup_requires_confirmation(project):
    frame = output(project, "clip")
    assert CleanUnusedSequences.execute(SimpleNamespace(), bpy.context) == {"CANCELLED"}
    assert frame.exists()


def test_cleanup_skips_folders_without_frames_and_rechecks_files(project):
    frame = output(project, "clip")
    empty = project.parent / "AnyImage" / "empty"
    empty.mkdir()
    (empty / ".anyimage").touch()
    preview = anyimage.unused_sequences()
    assert set(preview) == {frame.parent}
    (frame.parent / "notes.txt").touch()
    with pytest.raises(ValueError, match="usage changed"):
        anyimage.clean_unused_sequences(preview)
    assert frame.exists() and empty.exists()


def test_api_cleanup_rechecks_reviewed_snapshot(project):
    frame = output(project, "clip")
    preview = anyimage.unused_sequences()
    image = bpy.data.images.load(str(frame))
    with pytest.raises(ValueError, match="usage changed"):
        anyimage.clean_unused_sequences(preview)
    assert frame.exists()
    bpy.data.images.remove(image)
    assert anyimage.clean_unused_sequences(anyimage.unused_sequences()) == 1
    assert not frame.parent.exists()
