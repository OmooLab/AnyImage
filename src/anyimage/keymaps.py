import sys

import bpy

from .common import tool_status
from .operators.clipboard_image import PasteClipboardImage
from .tools import CutoutTool


_items = []
_PRIMARY_MODIFIER = {"oskey": True} if sys.platform == "darwin" else {"ctrl": True}


def register():
    window_manager = getattr(bpy.context, "window_manager", None)
    keyconfigs = getattr(window_manager, "keyconfigs", None)
    addon_keyconfig = getattr(keyconfigs, "addon", None)
    if addon_keyconfig is None:
        return

    tool_status.register(addon_keyconfig.keymaps)
    for name, space in (("3D View", "VIEW_3D"), ("Node Editor", "NODE_EDITOR")):
        keymap = addon_keyconfig.keymaps.new(name=name, space_type=space)
        item = keymap.keymap_items.new(PasteClipboardImage.bl_idname, "V", "PRESS",
                                       shift=True, **_PRIMARY_MODIFIER)
        _items.append((keymap, item))

    object_keymap = addon_keyconfig.keymaps.new(name="Object Mode", space_type="EMPTY")
    item = object_keymap.keymap_items.new("wm.tool_set_by_id", "C", "PRESS", head=True)
    item.properties.name = CutoutTool.bl_idname
    _items.append((object_keymap, item))


def unregister():
    for keymap, item in _items:
        keymap.keymap_items.remove(item)
    _items.clear()
    tool_status.unregister()
