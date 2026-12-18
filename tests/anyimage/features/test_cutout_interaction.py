import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from anyimage import TRANSLATIONS
from anyimage.common.selection import SelectionPath
from anyimage.common import image_gesture, viewport
from anyimage.features.cutout import ai_operators
from anyimage.features.cutout import operators as cutout_main


class Pie:
    def __init__(self):
        self.calls = []

    def operator(self, identifier, **options):
        operator = SimpleNamespace()
        self.calls.append((identifier, options, operator))
        return operator


class WindowManager:
    def __init__(self):
        self.pie = Pie()
        self.events = []

    def popup_menu_pie(self, _event, draw, **_options):
        self.events.append(_event)
        menu = SimpleNamespace(layout=SimpleNamespace(menu_pie=lambda: self.pie))
        draw(menu, None)


def cutout_context(
    window_manager,
    edge_length=0.1,
    generate_normal=False,
    alpha_threshold=0.9,
    fine_outline=True,
):
    settings = SimpleNamespace(
        cutout_edge_length=edge_length,
        cutout_generate_normal=generate_normal,
        cutout_model="MOGE3_VITL",
        cutout_alpha_threshold=alpha_threshold,
        cutout_fine_outline=fine_outline,
    )
    return SimpleNamespace(
        window_manager=window_manager,
        scene=SimpleNamespace(anyimage_settings=settings),
    )


def cutout_source(name="Source", size=(2048, 1024)):
    return SimpleNamespace(type="EMPTY", empty_display_type="IMAGE", name=name, data=SimpleNamespace(size=size))


@pytest.mark.parametrize(("ready", "generate_normal"), [(False, True), (True, True), (True, False)])
def test_shape_menu_captures_selection_and_settings_before_redraw(monkeypatch, ready, generate_normal):
    manager = WindowManager()
    context = cutout_context(manager, edge_length=0.05, generate_normal=generate_normal, alpha_threshold=0.1)
    monkeypatch.setattr(ai_operators, "model_ready", lambda key: key == "MOGE3_VITL" and ready)
    original_to_json = SelectionPath.to_json
    serialized = []

    def record_to_json(path):
        serialized.append(original_to_json(path))
        return serialized[-1]

    def delayed_popup(_event, draw, **_options):
        settings = context.scene.anyimage_settings
        settings.cutout_gesture = "LASSO"
        settings.cutout_model = "MOGE2_VITS_NORMAL"
        settings.cutout_fine_outline = False
        draw(SimpleNamespace(layout=SimpleNamespace(menu_pie=lambda: manager.pie)), None)

    monkeypatch.setattr(SelectionPath, "to_json", record_to_json)
    manager.popup_menu_pie = delayed_popup
    path = SelectionPath(points=((0, 0), (10, 0), (0, 10)))
    ai_operators.CutoutGesture.show_shape_menu(
        context, object(), cutout_source(), path, gesture="POLYLINE",
    )
    calls = manager.pie.calls
    local = "anyimage.cutout"
    ai = "anyimage.cutout_ai"
    expected = [ai if ready and generate_normal else local] * 2
    assert [call[0] for call in calls] == expected + ([ai, ai] if ready else [])
    assert [call[2].shape for call in calls] == ["FLAT", "SOLID"] + (["DEPTH_SYMMETRY", "DEPTH_SOLID"] if ready else [])
    assert [call[1]["text"] for call in calls[:2]] == ["Flat", "Solid"]
    catalog = TRANSLATIONS["zh_HANS"]
    labels = [catalog[options["text_ctxt"], options["text"]] for _, options, _ in calls]
    assert labels == ["面片", "体块"] + (["对称凹凸", "凹凸体块"] if ready else [])
    assert len(serialized) == 1
    assert set(json.loads(serialized[0])) == {"points"}
    for identifier, _, operator in calls:
        assert getattr(operator, "model", None) == ("MOGE3_VITL" if identifier == ai else None)
        assert operator.selection_path_json == serialized[0]
        assert SelectionPath.from_json(operator.selection_path_json) == path
        assert operator.edge_length == 0.05
        assert operator.alpha_threshold == 0.1
        assert operator.fine_outline is True
        assert operator.gesture == "POLYLINE"


def test_cutout_lasso_submission_passes_only_the_selected_path(monkeypatch):
    source = cutout_source()
    window_manager = WindowManager()
    context = cutout_context(window_manager)
    monkeypatch.setattr(ai_operators, "model_ready", lambda _: False)
    path = SelectionPath(points=((0, 0), (10, 0), (0, 10)))
    operator = SimpleNamespace(source_object_name=source.name, gesture="LASSO",
                               show_shape_menu=ai_operators.CutoutGesture.show_shape_menu)
    result = cutout_main.CutoutGesture._submit_selection_path(operator, context, object(), source, path)
    assert result == {"FINISHED"}
    assert SelectionPath.from_json(window_manager.pie.calls[0][2].selection_path_json) == path


@pytest.mark.parametrize("finish", ("START", "DOUBLE_CLICK", "RAW_DOUBLE_CLICK", "RET", "NUMPAD_ENTER"))
def test_cutout_polyline_edits_and_submits_through_shared_gesture(monkeypatch, finish):
    window_manager = WindowManager()
    context = cutout_context(window_manager)
    context.area = SimpleNamespace(tag_redraw=Mock())
    context.region = context.region_data = object()
    context.scene.anyimage_settings.cutout_gesture = "POLYLINE"
    source = cutout_source()
    monkeypatch.setattr(image_gesture.time, "monotonic", lambda: 1.0)
    monkeypatch.setattr(image_gesture, "image_empty_bounds", lambda _source: None)
    monkeypatch.setattr(image_gesture, "screen_path_to_image_pixels", lambda path, *_args: path)
    monkeypatch.setattr(ai_operators, "model_ready", lambda _: False)
    class Gesture(image_gesture.ImageGesture, SimpleNamespace):
        confirm_on_release = cutout_main.CutoutGesture.confirm_on_release
        _submit_selection_path = cutout_main.CutoutGesture._submit_selection_path

    operator = Gesture(
        _source_object=source, _source_image=source.data, _source_matrix=None,
        active_tool_id="anyimage.cutout", _path=[(0, 0)],
        _double_click_interval=0.35,
        _finish=Mock(),
        show_shape_menu=ai_operators.CutoutGesture.show_shape_menu,
    )
    cutout_main.CutoutGesture._read_gesture_settings(operator, context)

    def event(kind, value="PRESS", point=(100, 100)):
        return cutout_main.CutoutGesture.modal(operator, context, SimpleNamespace(
            type=kind, value=value, mouse_region_x=point[0], mouse_region_y=point[1],
        ))

    assert event("RET") == {"RUNNING_MODAL"}
    event("LEFTMOUSE", point=(100, 0))
    event("LEFTMOUSE", point=(100, 100))
    event("RIGHTMOUSE")
    assert operator._path == [(0, 0), (100, 0)]
    event("LEFTMOUSE", point=(100, 100))
    if finish == "START":
        result = event("LEFTMOUSE", point=(0, 0))
    elif finish == "DOUBLE_CLICK":
        result = event("LEFTMOUSE", "DOUBLE_CLICK")
    elif finish == "RAW_DOUBLE_CLICK":
        result = event("LEFTMOUSE", "PRESS")
    else:
        result = event(finish)
    assert result == {"RUNNING_MODAL"}
    assert window_manager.events == []
    operator._finish.assert_not_called()
    points = tuple(operator._path)
    assert event("MOUSEMOVE", point=(200, 200)) == {"RUNNING_MODAL"}
    assert event("RIGHTMOUSE") == {"RUNNING_MODAL"}
    assert tuple(operator._path) == points
    release_type = "LEFTMOUSE" if finish in {"START", "DOUBLE_CLICK", "RAW_DOUBLE_CLICK"} else finish
    assert event("SPACE", "RELEASE") == {"RUNNING_MODAL"}
    result = event(release_type, "RELEASE")
    assert result == {"FINISHED"}
    assert len(window_manager.events) == 1
    assert window_manager.events[0].value == "RELEASE"
    operator._finish.assert_called_once_with(context)
    submitted = window_manager.pie.calls[0][2]
    assert submitted.gesture == "POLYLINE"
    assert SelectionPath.from_json(submitted.selection_path_json).points == ((0, 0), (100, 0), (100, 100))


@pytest.mark.parametrize("reason", ("ESC", "TOOL_SWITCH"))
def test_cutout_polyline_cancel_cleans_preview(monkeypatch, reason):
    context = SimpleNamespace()
    operator = SimpleNamespace(
        gesture="POLYLINE", active_tool_id="anyimage.cutout", _finish=Mock(),
        _polyline_confirm_type="LEFTMOUSE",
    )
    monkeypatch.setattr(viewport, "active_view3d_tool_id", lambda _context: "other" if reason == "TOOL_SWITCH" else None)
    result = cutout_main.CutoutGesture.modal(operator, context, SimpleNamespace(type=reason, value="PRESS"))
    assert result == {"CANCELLED"}
    operator._finish.assert_called_once_with(context)
