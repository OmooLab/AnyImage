from types import SimpleNamespace
from unittest.mock import Mock

import bpy
import pytest
from PIL import Image

from anyimage.common.animation import sequence_output, start_sequence_session
from anyimage.operators.clean_sequences import CleanUnusedSequences, unused_sequences


@pytest.fixture
def project(tmp_path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    project = tmp_path / "project.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(project))
    yield project
    bpy.ops.wm.read_factory_settings(use_empty=True)
    start_sequence_session(None)


def output(project, name):
    source = dict(project=str(project), name=name, start=1, count=2)
    with sequence_output(source, extension="png") as paths:
        for path in paths:
            Image.new("RGBA", (2, 2), "red").save(path)
        return paths[0]


def test_cleanup_only_deletes_verified_outputs_from_previous_sessions(project):
    unused = output(project, "unused")
    other = output(project.with_name("other.blend"), "other")
    mixed = output(project, "mixed")
    (mixed.parent / "frame.9999.png").touch()
    manual = unused.parent.parent / "manual"
    manual.mkdir()
    (manual / unused.name).touch()
    assert unused_sequences() == {}
    start_sequence_session(None)
    current = output(project, "current")
    operator = SimpleNamespace(report=Mock(), layout=Mock())
    manager = Mock()
    manager.invoke_props_dialog.return_value = {"RUNNING_MODAL"}
    context = SimpleNamespace(window_manager=manager)
    assert CleanUnusedSequences.invoke(operator, context, None) == {"RUNNING_MODAL"}
    assert set(operator._unused) == {unused.parent}
    assert sum(operator._unused[unused.parent].values()) == 2 * unused.stat().st_size
    CleanUnusedSequences.draw(operator, context)
    assert unused.exists()
    assert CleanUnusedSequences.execute(operator, context) == {"FINISHED"}
    assert not unused.parent.exists()
    assert all(path.exists() for path in (other, mixed, current, manual / unused.name))


@pytest.mark.parametrize("kind", ["image", "strip"])
def test_new_reference_invalidates_cleanup_confirmation(project, kind):
    frame = output(project, "clip")
    start_sequence_session(None)
    operator = SimpleNamespace(report=Mock(), _unused=unused_sequences())
    assert set(operator._unused) == {frame.parent}
    second = frame.with_name("frame.0002.png")
    if kind == "image":
        image = bpy.data.images.load(str(second))
        image.filepath_raw = bpy.path.relpath(str(second))
    else:
        editor = bpy.context.scene.sequence_editor_create()
        editor.strips.new_image("Clip", str(second), 1, 1)
    assert not unused_sequences()
    assert CleanUnusedSequences.execute(operator, bpy.context) == {"CANCELLED"}
    assert frame.exists() and second.exists()


def test_cleanup_requires_confirmation(project):
    frame = output(project, "clip")
    start_sequence_session(None)
    assert CleanUnusedSequences.execute(SimpleNamespace(), bpy.context) == {"CANCELLED"}
    assert frame.exists()
