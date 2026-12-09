from itertools import product
import struct
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch
import bpy

from tests.support.blender import BlenderTestCase


class ClipboardImageTest(BlenderTestCase):
    def setUp(self):
        super().setUp()
        from anyimage.operators.clipboard_image import actions, brush, clipboard, operators

        self.actions, self.brush = actions, brush
        self.clipboard, self.clipboard_image = clipboard, operators

    def test_local_movie_uri(self):
        parse = self.clipboard._single_file_uri
        uri = "file:///tmp/%E5%BD%95%20screen.mp4"
        for prefix in ("# files", "copy", "cut"):
            self.assertEqual(parse(prefix + "\r\n" + uri + "\n").name, "录 screen.mp4")
        for value in ("", uri + "\n" + uri, "file://other/a.mov", "https://example.org/a.mov"):
            self.assertIsNone(parse(value))

    def test_file_clipboard_commands(self):
        uri = b"file:///tmp/clip%201.mov"
        with patch.object(sys, "platform", "darwin"), patch.object(
                self.clipboard.subprocess, "check_output", return_value=uri):
            self.assertEqual(self.clipboard.read_clipboard_file().name, "clip 1.mov")
        for tool in ("wl-paste", "xclip"):
            with patch.object(sys, "platform", "linux"), patch.object(
                    self.clipboard.shutil, "which", side_effect=lambda name: name if name == tool else None), patch.object(
                    self.clipboard, "_run_image_command", side_effect=[None, b"copy\n" + uri]) as run:
                self.assertEqual(self.clipboard.read_clipboard_file().name, "clip 1.mov")
                self.assertEqual(run.call_args.args[0][0], tool)
                self.assertIn("x-special/gnome-copied-files", run.call_args.args[0])

    def test_linux_clipboard_limits_output_before_reading(self):
        def run(command, *, stdout, **kwargs):
            stdout.write(b"png")
            return SimpleNamespace(returncode=0)

        with patch.object(self.clipboard.subprocess, "run", run):
            self.assertEqual(self.clipboard._run_image_command(["wl-paste"]), b"png")
            with patch.object(self.clipboard, "MAX_CLIPBOARD_IMAGE_SIZE", 2):
                with self.assertRaises(self.clipboard.ClipboardImageError):
                    self.clipboard._run_image_command(["wl-paste"])

    def test_registers_and_removes_shortcuts(self):

        keymaps = bpy.context.window_manager.keyconfigs.addon.keymaps
        with patch.object(self.fake_bpy.context, "window_manager", bpy.context.window_manager, create=True):
            self.keymaps.register()
            try:
                for name in ("3D View", "Node Editor"):
                    item = keymaps[name].keymap_items["anyimage.paste_clipboard_image"]
                    self.assertEqual(item.type, "V")
                    self.assertTrue(item.shift)
                    self.assertTrue(item.oskey if sys.platform == "darwin" else item.ctrl)
                cutout = keymaps["Object Mode"].keymap_items["wm.tool_set_by_id"]
                self.assertEqual((cutout.type, cutout.value), ("C", "PRESS"))
                self.assertEqual(cutout.properties.name, self.keymaps.CutoutTool.bl_idname)
            finally:
                self.keymaps.unregister()
        self.assertNotIn(self.keymaps.tool_status.KEYMAP_NAME, keymaps)

    def test_routes_supported_contexts(self):
        target = self.actions.target_for_context
        self.assertEqual(target(self.make_context("VIEW_3D")), "IMAGE_EMPTY")
        for mode in ("SCULPT", "PAINT_VERTEX", "PAINT_TEXTURE"):
            self.assertEqual(target(self.make_context("VIEW_3D", mode)), "TOOL_TEXTURE")
        for tree in ("ShaderNodeTree", "CompositorNodeTree", "GeometryNodeTree"):
            self.assertEqual(target(self.make_context("NODE_EDITOR", tree_type=tree)), "NODE")

    def test_rejects_unsupported_node_tree(self):
        self.assertIsNone(self.actions.target_for_context(self.make_context("NODE_EDITOR", tree_type="TextureNodeTree")))

    def test_rejects_unsupported_view_modes(self):
        for mode in ("EDIT_MESH", "POSE", "EDIT_GREASE_PENCIL", "PAINT_GREASE_PENCIL"):
            context = self.make_context("VIEW_3D", mode)
            self.assertIsNone(self.actions.target_for_context(context))
            self.assertFalse(self.clipboard_image.PasteClipboardImage.poll(context))

    def test_node_type_follows_the_world_space(self):
        node_type = self.actions._node_type_for_space
        space = SimpleNamespace(tree_type="ShaderNodeTree", shader_type="WORLD")
        self.assertEqual(node_type(space), "ShaderNodeTexEnvironment")
        space.shader_type = "OBJECT"
        self.assertEqual(node_type(space), "ShaderNodeTexImage")
        space.id = SimpleNamespace(bl_rna=SimpleNamespace(identifier="World"))
        self.assertEqual(node_type(space), "ShaderNodeTexEnvironment")

    def test_node_location_matches_native_ui_scale_and_anchor_offset(self):
        view = SimpleNamespace(region_to_view=Mock(return_value=(200.0, 100.0)))
        context = SimpleNamespace(
            region=SimpleNamespace(view2d=view),
            preferences=SimpleNamespace(system=SimpleNamespace(ui_scale=2.0)),
            space_data=SimpleNamespace(cursor_location=(12.0, -8.0)),
        )
        event = SimpleNamespace(mouse_region_x=80, mouse_region_y=60)
        self.assertEqual(self.actions._node_location(context, event), (85.0, 55.0))
        view.region_to_view.assert_called_once_with(80, 60)
        self.assertEqual(self.actions._node_location(context, None), (12.0, -8.0))

    def test_reference_image_uses_drag_and_drop_size(self):
        reference = SimpleNamespace(select_set=Mock())
        objects = SimpleNamespace(new=Mock(return_value=reference))
        context = SimpleNamespace(
            mode="OBJECT",
            space_data=SimpleNamespace(type="VIEW_3D", overlay=SimpleNamespace(show_overlays=False, show_extras=False)),
            collection=SimpleNamespace(objects=SimpleNamespace(link=Mock())),
            selected_objects=(),
            view_layer=SimpleNamespace(objects=SimpleNamespace(active=None)),
            region_data=None,
        )
        image = SimpleNamespace(name="Clipboard", size=(1920, 1080))

        with patch.object(self.actions.bpy.data, "objects", objects, create=True):
            result = self.actions.add_reference_image(
                context,
                image,
                location=(1.0, 2.0, 3.0),
            )

            overlay = context.space_data.overlay
            self.assertTrue(overlay.show_overlays)
            self.assertTrue(overlay.show_extras)
            overlay.show_overlays = overlay.show_extras = False
            with patch.object(self.actions, "addon_preferences", return_value=SimpleNamespace(auto_material_preview=False)):
                self.actions.add_reference_image(context, image, location=(1, 2, 3))
            self.assertFalse(overlay.show_overlays)
            self.assertFalse(overlay.show_extras)

        self.assertIs(result, reference)
        self.assertEqual(reference.empty_display_size, 5.0)

    def test_empty_clipboard_leaves_selected_target_untouched(self):
        operator = self.clipboard_image.PasteClipboardImage()
        with (
            patch.object(self.clipboard_image, "read_clipboard_file", return_value=None),
            patch.object(self.clipboard_image, "read_clipboard_image",
                         side_effect=self.clipboard.ClipboardImageUnavailable),
            patch.object(self.clipboard_image, "replacement_for_context") as resolve,
            patch.object(self.clipboard_image, "clipboard_source") as acquire,
        ):
            self.assertEqual(operator.execute(self.make_context("VIEW_3D")), {"PASS_THROUGH"})
        resolve.assert_not_called()
        acquire.assert_not_called()

    def test_replacement_operator_remains_registered_with_undo(self):
        operator = self.clipboard_image.PasteClipboardImage
        self.assertEqual(self.anyimage.CLASSES.count(operator), 1)
        self.assertIn("UNDO", operator.bl_options)

    def test_stencil_dimensions_preserve_scale_and_image_aspect(self):
        dimensions = self.brush._stencil_dimensions
        self.assertEqual(dimensions((1920, 1080), (400, 200)), (400, 225))
        self.assertEqual(dimensions((800, 1200), (128, 256)), (256 * 2 / 3, 256))

    def test_vertex_and_texture_paint_use_unbiased_white(self):
        for mode in ("PAINT_VERTEX", "PAINT_TEXTURE"):
            brush = SimpleNamespace(color=(0.2, 0.4, 0.8))
            unified = SimpleNamespace(color=(0.8, 0.4, 0.2))
            paint = SimpleNamespace(unified_paint_settings=unified)
            settings = SimpleNamespace(**{self.brush.PAINT_SETTINGS_BY_MODE[mode]: paint})
            self.brush._set_unbiased_paint_color(SimpleNamespace(mode=mode, tool_settings=settings), brush)
            self.assertEqual(brush.color, (1, 1, 1))
            self.assertEqual(unified.color, (1, 1, 1))

    def test_sculpt_keeps_brush_color(self):
        brush = SimpleNamespace(color=(0.2, 0.4, 0.8))
        self.brush._set_unbiased_paint_color(SimpleNamespace(mode="SCULPT"), brush)
        self.assertEqual(brush.color, (0.2, 0.4, 0.8))

    def test_wraps_info_dib_as_bmp(self):
        dib = build_dib_header(40, width=1, height=1, bit_count=24, compression=0) + bytes(4)
        bmp = self.clipboard.dib_to_bmp(dib)
        self.assertEqual(struct.unpack_from("<2sIHHI", bmp), (b"BM", len(bmp), 0, 0, 54))
        self.assertEqual(bmp[14:], dib)

    def test_core_dib_accounts_for_three_byte_palette(self):
        header = struct.pack("<IHHHH", 12, 1, 1, 1, 1)
        bmp = self.clipboard.dib_to_bmp(header + bytes(6 + 4))
        self.assertEqual(struct.unpack_from("<I", bmp, 10)[0], 32)
        with self.assertRaises(self.clipboard.ClipboardImageError):
            self.clipboard.dib_to_bmp(header + bytes(5))

    def test_rejects_truncated_dib(self):
        with self.assertRaises(self.clipboard.ClipboardImageError):
            self.clipboard.dib_to_bmp(b"\x28\x00\x00\x00")

    def test_bitfields_preserve_pixels_with_external_or_embedded_masks(self):
        headers = [(40, True), (108, False), (108, True), (124, False), (124, True)]
        for (size, external), (compression, length), bits, height in product(
            headers, [(3, 12), (6, 16)], [16, 32], [-2, 2],
        ):
            with self.subTest(size=size, external=external, compression=compression, bits=bits, height=height):
                header = build_dib_header(size, width=3, height=height, bit_count=bits, compression=compression)
                stride = ((3 * bits + 31) // 32) * 4
                pixels = bytes(range(stride * abs(height)))
                table = build_dib_header(bit_count=bits)[40:40 + length] if external else b""
                bmp = self.clipboard.dib_to_bmp(header + table + pixels)
                offset = struct.unpack_from("<I", bmp, 10)[0]
                self.assertEqual(offset, 14 + size + len(table))
                self.assertEqual(bmp[offset:], pixels)

    def test_preserves_pixels_that_match_embedded_masks(self):
        for header_size in (108, 124):
            for compression, mask_size in ((0, 12), (3, 12), (6, 16)):
                with self.subTest(header_size=header_size, compression=compression):
                    header = build_dib_header(header_size, compression=compression)
                    pixels = header[40:40 + mask_size] + bytes(64 - mask_size)

                    bmp = self.clipboard.dib_to_bmp(header + pixels)

                    offset = struct.unpack_from("<I", bmp, 10)[0]
                    self.assertEqual(offset, 14 + header_size)
                    self.assertEqual(bmp[offset:], pixels)

    def test_requires_matching_alpha_mask_before_skipping_table(self):
        header = build_dib_header(compression=6)
        pixels = header[40:52] + bytes(52)
        dib = header + pixels + bytes(16)

        bmp = self.clipboard.dib_to_bmp(dib)

        self.assertEqual(struct.unpack_from("<I", bmp, 10)[0], 138)

    def test_bitfields_account_for_color_table(self):
        header = build_dib_header()
        struct.pack_into("<I", header, 32, 2)
        masks = header[40:52]
        colors = bytes(8)
        pixels = bytes(range(64))

        bmp = self.clipboard.dib_to_bmp(header + masks + colors + pixels)

        offset = struct.unpack_from("<I", bmp, 10)[0]
        self.assertEqual(offset, 158)
        self.assertEqual(bmp[offset:], pixels)

    def test_v5_profile_is_excluded_from_pixel_data(self):
        for profile_before in (False, True):
            for duplicate in (False, True):
                with self.subTest(profile_before=profile_before, duplicate=duplicate):
                    header = build_dib_header()
                    masks = header[40:52] if duplicate else b""
                    # A normal pixel array may begin with the mask values.
                    pixels = header[40:52] + bytes(52)
                    profile = bytes(32)
                    profile_offset = 124 + len(masks) + (0 if profile_before else 64)
                    struct.pack_into("<I", header, 56, 0x4D424544)  # PROFILE_EMBEDDED
                    struct.pack_into("<II", header, 112, profile_offset, len(profile))
                    payload = profile + pixels if profile_before else pixels + profile

                    bmp = self.clipboard.dib_to_bmp(header + masks + payload)

                    offset = struct.unpack_from("<I", bmp, 10)[0]
                    expected = 138 + len(masks) + (len(profile) if profile_before else 0)
                    self.assertEqual(offset, expected)
                    self.assertEqual(bmp[offset:offset + 64], pixels)

    def test_rejects_incomplete_bitfields_pixels_and_masks(self):
        for size, (compression, mask_size) in product((40, 108, 124), ((3, 12), (6, 16))):
            header = build_dib_header(size, compression=compression)
            for length in (0, mask_size - 1, 63):
                with self.assertRaises(self.clipboard.ClipboardImageError):
                    self.clipboard.dib_to_bmp(header + bytes(length))

    def test_rejects_invalid_bitfields_dimensions_and_depth(self):
        for options in ({"width": 0}, {"width": -1}, {"height": 0}, {"bit_count": 24}):
            with self.subTest(options=options):
                with self.assertRaises(self.clipboard.ClipboardImageError):
                    self.clipboard.dib_to_bmp(build_dib_header(**options) + bytes(64))

    def test_rejects_out_of_range_v5_profile(self):
        for profile_offset, profile_size in ((120, 4), (188, 32)):
            with self.subTest(profile_offset=profile_offset, profile_size=profile_size):
                header = build_dib_header()
                struct.pack_into("<II", header, 112, profile_offset, profile_size)
                with self.assertRaises(self.clipboard.ClipboardImageError):
                    self.clipboard.dib_to_bmp(header + bytes(64))

    @staticmethod
    def make_context(area_type, mode="OBJECT", **space_options):
        return SimpleNamespace(
            area=SimpleNamespace(type=area_type),
            mode=mode,
            region=SimpleNamespace(type="WINDOW"),
            space_data=SimpleNamespace(**space_options),
        )

def build_dib_header(
    header_size=124, *, width=8, height=2, bit_count=32, compression=3,
):
    header = bytearray(header_size)
    struct.pack_into(
        "<IiiHHIIiiII", header, 0,
        header_size, width, height, 1, bit_count, compression, 0, 0, 0, 0, 0,
    )
    if header_size >= 56:
        masks = (0xF800, 0x07E0, 0x001F, 0) if bit_count == 16 else (
            0x00FF0000, 0x0000FF00, 0x000000FF, 0xFF000000,
        )
        struct.pack_into("<4I", header, 40, *masks)
    return header
