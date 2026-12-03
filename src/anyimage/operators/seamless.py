import csv
from collections import Counter

import bpy

from ..common.node import load_node_group
from ..common.viewport import apply_material_preview


OBJECT_TYPES = {"MESH", "CURVE", "CURVES", "SURFACE", "FONT", "META", "VOLUME", "POINTCLOUD", "GREASEPENCIL"}


def compositor(scene):
    if bpy.app.version >= (5, 0, 0):
        return scene.compositing_node_group
    return scene.node_tree


def is_seamless(node):
    return node.type == "GROUP" and node.node_tree and node.node_tree.name == "O Seamless"


def seamless_groups(scene):
    tree = compositor(scene)
    if not tree:
        return []
    nodes = [node for node in tree.nodes if is_seamless(node)]
    labels = [node.label.strip() or node.name for node in nodes]
    counts = Counter(labels)
    return [(node, label if counts[label] == 1 else f"{label} ({node.name})")
            for node, label in zip(nodes, labels)]


def selected_names(context):
    return {obj.name for obj in context.selected_objects if obj.type in OBJECT_TYPES}


def group_crypto(node):
    for link in node.inputs["Matte"].links:
        crypto = link.from_node
        if (crypto.bl_idname == "CompositorNodeCryptomatteV2"
                and link.from_socket.name == "Matte" and crypto.layer_name.endswith(".CryptoObject")):
            return crypto
    return None


def members(crypto):
    return set(next(csv.reader([crypto.matte_id], quoting=csv.QUOTE_NONE, escapechar="\\")))


def set_members(crypto, names):
    crypto.matte_id = ",".join(name.replace("\\", "\\\\").replace(",", "\\,") for name in sorted(names))


def connect_crypto(node, layer, names):
    tree = node.id_data
    crypto = tree.nodes.new("CompositorNodeCryptomatteV2")
    crypto.parent = node.parent
    crypto.hide = True
    crypto.width = node.width
    crypto.location = node.location.x, node.location.y + 50
    crypto.layer_name = layer
    set_members(crypto, names)
    tree.links.new(crypto.outputs["Matte"], node.inputs["Matte"])
    tree.links.new(crypto.outputs["Pick"], node.inputs["ID"])


def create_group(context, label, names):
    scene, layer = context.scene, context.view_layer
    tree = compositor(scene)
    if not scene.is_editable or (tree and not tree.is_editable):
        raise RuntimeError("The compositor is read-only")
    asset = load_node_group("O Seamless")
    if not tree and bpy.app.version < (5, 0, 0):
        scene.use_nodes = True
    elif not tree:
        before = set(bpy.data.node_groups)
        bpy.ops.node.new_compositing_node_group()
        scene.compositing_node_group, = set(bpy.data.node_groups) - before
    tree = compositor(scene)
    if not tree.nodes:
        source = tree.nodes.new("CompositorNodeRLayers")
        source.layer = layer.name
        if bpy.app.version < (5, 0, 0):
            output = tree.nodes.new("CompositorNodeComposite")
        else:
            tree.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
            output = tree.nodes.new("NodeGroupOutput")
        tree.links.new(source.outputs["Image"], output.inputs["Image"])
    sources = [n for n in tree.nodes if n.type == "R_LAYERS"
               and n.scene in (None, scene) and n.layer == layer.name]
    if len(sources) != 1:
        raise RuntimeError("Expected one Render Layers node for the active view layer")
    source = sources[0]
    tail = source
    seen = set()
    while True:
        downstream = [link.to_socket for link in tail.outputs["Image"].links]
        following = [socket.node for socket in downstream if socket.name == "Image" and is_seamless(socket.node)]
        if not following:
            break
        if len(following) != 1 or following[0] in seen:
            raise RuntimeError("Check the Seamless image chain")
        tail = following[0]
        seen.add(tail)
    if not downstream:
        raise RuntimeError("Check the Seamless image chain")

    if bpy.app.version < (5, 0, 0):
        scene.use_nodes = True
    layer.use_pass_z = True
    layer.use_pass_cryptomatte_object = True
    scene.render.compositor_precision = "FULL"
    node = tree.nodes.new("CompositorNodeGroup")
    node.node_tree = asset
    node.label = label
    node.width = 220
    node.location = tail.location.x + tail.width + 80, tail.location.y
    for socket in downstream:
        target = socket.node
        if not target.parent:
            target.location.x = max(target.location.x, node.location.x + node.width + 90)
            if target.type == "REROUTE":
                for link in target.outputs[0].links:
                    output = link.to_node
                    if not output.parent and output.type in {"GROUP_OUTPUT", "VIEWER", "COMPOSITE"}:
                        x = max(output.location.x, target.location.x + 160)
                        y = target.location.y + (-45 if output.type == "VIEWER" else 35)
                        output.location = x, y
        tree.links.new(node.outputs["Image"], socket)
    tree.links.new(tail.outputs["Image"], node.inputs["Image"])
    tree.links.new(source.outputs["Depth"], node.inputs["Depth"])
    connect_crypto(node, layer.name + ".CryptoObject", names)
    preview_group(context)


def preview_group(context):
    apply_material_preview(context)
    if context.area and context.area.type == "VIEW_3D":
        context.space_data.shading.use_compositor = "ALWAYS"


class CreateSeamlessGroup(bpy.types.Operator):
    bl_idname = "anyimage.create_seamless_group"
    bl_label = "New Seamless Group…"
    bl_options = {"UNDO"}

    group_name: bpy.props.StringProperty(name="Group Name", options={"SKIP_SAVE"})

    def invoke(self, context, event):
        labels = {node.label or node.name for node, _ in seamless_groups(context.scene)}
        base = context.object.name
        self.group_name = base
        index = 1
        while self.group_name in labels:
            self.group_name = f"{base}.{index:03}"
            index += 1
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        names = selected_names(context)
        if not names or not self.group_name.strip():
            return {"CANCELLED"}
        try:
            create_group(context, self.group_name.strip(), names)
        except RuntimeError as error:
            self.report({"WARNING"}, str(error))
            return {"CANCELLED"}
        return {"FINISHED"}


class SetSeamlessGroup(bpy.types.Operator):
    bl_idname = "anyimage.set_seamless_group"
    bl_label = "Set Seamless Group"
    bl_options = {"UNDO"}

    node_name: bpy.props.StringProperty(options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        names = selected_names(context)
        changes = []
        for node, _ in seamless_groups(context.scene):
            if self.node_name and node.name != self.node_name:
                continue
            crypto = group_crypto(node)
            if not crypto or not node.id_data.is_editable:
                self.report({"WARNING"}, "Check the Seamless Matte connection and edit permissions")
                return {"CANCELLED"}
            old = members(crypto)
            new = old | names if self.node_name else old - names
            if new != old:
                changes.append((node, crypto, new))
        if not changes:
            return {"CANCELLED"}
        for node, crypto, new in changes:
            if len(crypto.outputs["Matte"].links) > 1:
                connect_crypto(node, crypto.layer_name, new)
            else:
                set_members(crypto, new)
        if self.node_name:
            preview_group(context)
        return {"FINISHED"}
