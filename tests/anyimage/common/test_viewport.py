from types import SimpleNamespace

import pytest

from anyimage.common import viewport


@pytest.mark.parametrize("mode", ["WIREFRAME", "SOLID", "MATERIAL", "RENDERED"])
@pytest.mark.parametrize("use_scene_world", [False, True])
@pytest.mark.parametrize("enabled", [False, True])
def test_material_preview_preserves_other_shading_settings(monkeypatch, mode, use_scene_world, enabled):
    shading = SimpleNamespace(type=mode, use_scene_world=False, use_scene_world_render=False,
                              use_scene_lights=False, use_scene_lights_render=True, studiolight_intensity=0.6)
    addon = SimpleNamespace(preferences=SimpleNamespace(auto_material_preview=enabled))
    area = SimpleNamespace(type="VIEW_3D", spaces=SimpleNamespace(active=SimpleNamespace(shading=shading)))
    context = SimpleNamespace(view_layer=object(), screen=SimpleNamespace(areas=[area]),
                              preferences=SimpleNamespace(addons={"anyimage": addon}))
    monkeypatch.setattr(viewport, "bpy", SimpleNamespace(context=context))
    expected = vars(shading).copy()
    if enabled:
        expected["type"] = "RENDERED" if mode == "RENDERED" else "MATERIAL"
        if use_scene_world:
            expected["use_scene_world_render" if mode == "RENDERED" else "use_scene_world"] = True

    viewport.configure_viewport_shading(context.view_layer, area, use_scene_world=use_scene_world)
    assert vars(shading) == expected


@pytest.mark.parametrize("area", [None, SimpleNamespace(type="OUTLINER")])
def test_material_preview_skips_non_viewport_context(monkeypatch, area):
    context = SimpleNamespace(view_layer=object(), screen=SimpleNamespace(areas=[area]))
    monkeypatch.setattr(viewport, "bpy", SimpleNamespace(context=context))
    viewport.configure_viewport_shading(context.view_layer, area, use_scene_world=True)


def test_material_preview_skips_inactive_workspace(monkeypatch):
    original = object()
    current = SimpleNamespace(type="VIEW_3D", shading=SimpleNamespace(type="SOLID"))
    context = SimpleNamespace(view_layer=object(), screen=SimpleNamespace(areas=[]), space_data=current)
    monkeypatch.setattr(viewport, "bpy", SimpleNamespace(context=context))
    viewport.configure_viewport_shading(context.view_layer, original)
    assert current.shading.type == "SOLID"
