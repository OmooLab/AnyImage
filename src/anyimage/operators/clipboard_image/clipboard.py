import ctypes
import json
import shutil
import struct
import subprocess
import sys
import tempfile
from ctypes import wintypes
from os import SEEK_END
from pathlib import Path
from urllib.parse import unquote, urlsplit


CF_HDROP = 15
CF_DIB = 8
CF_DIBV5 = 17
BI_RGB = 0
BI_BITFIELDS = 3
BI_ALPHABITFIELDS = 6
MAX_CLIPBOARD_IMAGE_SIZE = 512 * 1024 * 1024
CLIPBOARD_COMMAND_TIMEOUT = 10
LINUX_IMAGE_FORMATS = (
    ("image/png", ".png"),
    ("image/jpeg", ".jpg"),
    ("image/tiff", ".tiff"),
    ("image/bmp", ".bmp"),
)


class ClipboardImageError(RuntimeError):
    pass


class ClipboardImageUnavailable(ClipboardImageError):
    pass


def dib_to_bmp(dib_data):
    if len(dib_data) < 12:
        raise ClipboardImageError("Clipboard DIB data is incomplete")

    header_size = struct.unpack_from("<I", dib_data)[0]
    if header_size == 12:
        bit_count = struct.unpack_from("<H", dib_data, 10)[0]
        colors = 1 << bit_count if bit_count <= 8 else 0
        pixel_offset = 12 + colors * 3
        if pixel_offset > len(dib_data):
            raise ClipboardImageError("Clipboard DIB pixel offset is out of range")
    elif header_size >= 40:
        pixel_offset = _info_dib_pixel_offset(dib_data, header_size)
    else:
        raise ClipboardImageError(f"Unsupported clipboard DIB header size: {header_size}")

    # Blender requires a 14-byte BMP file header before the clipboard DIB.
    return struct.pack("<2sIHHI", b"BM", 14 + len(dib_data), 0, 0, 14 + pixel_offset) + dib_data


def _info_dib_pixel_offset(dib_data, header_size):
    if len(dib_data) < header_size:
        raise ClipboardImageError("Clipboard DIB info header is incomplete")

    width, height = struct.unpack_from("<ii", dib_data, 4)
    bit_count, compression = struct.unpack_from("<HI", dib_data, 14)
    color_count = struct.unpack_from("<I", dib_data, 32)[0]
    if not color_count and bit_count <= 8:
        color_count = 1 << bit_count

    pixel_size = 0
    if compression in (BI_RGB, BI_BITFIELDS, BI_ALPHABITFIELDS):
        valid_bit_counts = (1, 4, 8, 16, 24, 32) if compression == BI_RGB else (16, 32)
        if width <= 0 or height == 0 or bit_count not in valid_bit_counts:
            raise ClipboardImageError(
                "Clipboard DIB dimensions or bit depth are invalid"
            )
        stride = ((width * bit_count + 31) // 32) * 4
        pixel_size = stride * abs(height)

    mask_size = {BI_BITFIELDS: 12, BI_ALPHABITFIELDS: 16}.get(compression, 0)
    pixel_offset = header_size + color_count * 4
    if header_size == 40:
        pixel_offset += mask_size
    pixel_end = len(dib_data)
    profile_before_pixels = False
    if header_size >= 124:
        profile_offset, profile_size = struct.unpack_from("<II", dib_data, 112)
        if profile_offset and profile_size:
            profile_end = profile_offset + profile_size
            if profile_offset < pixel_offset or profile_end > len(dib_data):
                raise ClipboardImageError("Clipboard DIB color profile is out of range")
            if pixel_size and profile_offset >= pixel_offset + pixel_size:
                pixel_end = profile_offset
            else:
                pixel_offset = profile_end
                profile_before_pixels = True

    # Windows 合成的 V4/V5 DIB 可能在头后再次附加完整掩码表。
    # 跳过后必须仍有完整像素数据，避免把开头的真实像素当成掩码。
    if (
        header_size in (108, 124)
        and mask_size
        and not profile_before_pixels
        and pixel_offset + mask_size + pixel_size <= pixel_end
        and dib_data[header_size:header_size + mask_size] == dib_data[40:40 + mask_size]
    ):
        pixel_offset += mask_size

    if pixel_offset > len(dib_data):
        raise ClipboardImageError("Clipboard DIB pixel offset is out of range")
    if pixel_offset + pixel_size > pixel_end:
        raise ClipboardImageError("Clipboard DIB pixel data is incomplete")
    return pixel_offset


def _single_file_uri(data):
    lines = [line for line in data.splitlines()
             if line and not line.startswith("#") and line not in {"copy", "cut"}]
    if len(lines) != 1:
        return None
    uri = urlsplit(lines[0])
    if uri.scheme == "file" and uri.netloc in {"", "localhost"} and uri.path.startswith("/"):
        return Path(unquote(uri.path))


def _windows_file():
    user32, _ = _windows_api()
    if not user32.IsClipboardFormatAvailable(CF_HDROP) or not user32.OpenClipboard(None):
        return None
    try:
        drop = user32.GetClipboardData(CF_HDROP)
        query = ctypes.WinDLL("shell32").DragQueryFileW
        query.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
        query.restype = wintypes.UINT
        if drop and query(drop, 0xFFFFFFFF, None, 0) == 1:
            buffer = ctypes.create_unicode_buffer(query(drop, 0, None, 0) + 1)
            if query(drop, 0, buffer, len(buffer)):
                return Path(buffer.value)
    finally:
        user32.CloseClipboard()


def read_clipboard_file():
    """Return a single local file offered by the clipboard."""
    if sys.platform == "win32":
        return _windows_file()
    if sys.platform == "darwin":
        script = """
        ObjC.import('AppKit')
        const items = $.NSPasteboard.generalPasteboard.pasteboardItems
        if (items.count === 1) {
            ObjC.unwrap(items.objectAtIndex(0).stringForType('public.file-url')) || ''
        }
        """
        try:
            data = subprocess.check_output(["osascript", "-l", "JavaScript", "-e", script],
                                           timeout=CLIPBOARD_COMMAND_TIMEOUT)
        except (OSError, subprocess.SubprocessError):
            return None
        return _single_file_uri(data.decode())
    if sys.platform.startswith("linux"):
        for command in _linux_commands():
            for mime in ("text/uri-list", "x-special/gnome-copied-files"):
                data = _run_image_command([*command, mime])
                if data:
                    return _single_file_uri(data.decode())


def read_clipboard_image():
    if sys.platform == "win32":
        return _read_windows_clipboard_image()
    if sys.platform == "darwin":
        return _read_macos_clipboard_image()
    if sys.platform.startswith("linux"):
        return _read_linux_clipboard_image()
    raise ClipboardImageUnavailable("Clipboard image paste is unavailable")


def clipboard_image_supported():
    return sys.platform in {"win32", "darwin"} or sys.platform.startswith("linux")


def _read_windows_clipboard_image():
    user32, kernel32 = _windows_api()

    png = user32.RegisterClipboardFormatW("PNG")
    if not user32.OpenClipboard(None):
        raise ClipboardImageError(f"Unable to open the Windows clipboard (error {ctypes.get_last_error()})")
    try:
        for fmt in (png, CF_DIBV5, CF_DIB):
            if fmt and user32.IsClipboardFormatAvailable(fmt):
                data = _read_windows_clipboard_data(user32, kernel32, fmt)
                return (data, ".png") if fmt == png else (dib_to_bmp(data), ".bmp")
    finally:
        user32.CloseClipboard()

    raise ClipboardImageUnavailable("The clipboard does not contain an image")


def _windows_api():
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
    user32.RegisterClipboardFormatW.restype = wintypes.UINT

    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalSize.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalSize.restype = ctypes.c_size_t
    return user32, kernel32


def _read_windows_clipboard_data(user32, kernel32, clipboard_format):
    data_handle = user32.GetClipboardData(clipboard_format)
    if not data_handle:
        error_code = ctypes.get_last_error()
        raise ClipboardImageError(
            f"Unable to read clipboard image data (error {error_code})"
        )

    data_size = kernel32.GlobalSize(data_handle)
    if data_size <= 0:
        raise ClipboardImageError("Clipboard image data is empty")
    if data_size > MAX_CLIPBOARD_IMAGE_SIZE:
        raise ClipboardImageError("Clipboard image is larger than 512 MiB")

    data_pointer = kernel32.GlobalLock(data_handle)
    if not data_pointer:
        error_code = ctypes.get_last_error()
        raise ClipboardImageError(
            f"Unable to lock clipboard image data (error {error_code})"
        )

    try:
        return ctypes.string_at(data_pointer, data_size)
    finally:
        kernel32.GlobalUnlock(data_handle)


def _read_macos_clipboard_image():
    osascript = shutil.which("osascript")
    if osascript is None:
        raise ClipboardImageError("macOS clipboard access requires osascript")

    with tempfile.TemporaryDirectory(prefix="blender-clipboard-") as directory:
        output_file = Path(directory) / "clipboard.png"
        _export_macos_clipboard_image(osascript, output_file)
        if output_file.exists():
            with output_file.open("rb") as output:
                if data := _read_image_file(output):
                    return data, ".png"
    raise ClipboardImageUnavailable("The clipboard does not contain an image")


def _export_macos_clipboard_image(osascript, output_file):
    output_path = json.dumps(str(output_file))
    script = f"""
ObjC.import('AppKit');

const pasteboard = $.NSPasteboard.generalPasteboard;
const image = $.NSImage.alloc.initWithPasteboard(pasteboard);
if (image) {{
    const bitmap = $.NSBitmapImageRep.imageRepWithData(image.TIFFRepresentation);
    if (!bitmap) {{
        throw new Error('Unable to create a bitmap from the clipboard image');
    }}
    const png = bitmap.representationUsingTypeProperties(
        $.NSBitmapImageFileTypePNG,
        $({{}})
    );
    if (!png || !png.writeToFileAtomically($({output_path}), true)) {{
        throw new Error('Unable to export the clipboard image as PNG');
    }}
}}
"""
    try:
        result = subprocess.run(
            [osascript, "-l", "JavaScript", "-e", script],
            capture_output=True,
            check=False,
            timeout=CLIPBOARD_COMMAND_TIMEOUT,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ClipboardImageError(
            f"Unable to access the macOS clipboard: {error}"
        ) from error

    if result.returncode == 0:
        return
    error_text = result.stderr.decode(errors="replace").strip()
    raise ClipboardImageError(
        error_text or "Unable to access the macOS clipboard"
    )


def _linux_commands():
    commands = []
    if wl := shutil.which("wl-paste"):
        commands.append([wl, "--no-newline", "--type"])
    if xclip := shutil.which("xclip"):
        commands.append([xclip, "-selection", "clipboard", "-o", "-t"])
    return commands


def _read_linux_clipboard_image():
    commands = _linux_commands()
    if not commands:
        raise ClipboardImageUnavailable("Install wl-clipboard or xclip to paste clipboard images on Linux")
    for command in commands:
        for mime_type, suffix in LINUX_IMAGE_FORMATS:
            data = _run_image_command([*command, mime_type])
            if data is not None:
                return data, suffix
    raise ClipboardImageUnavailable("The clipboard does not contain an image")


def _run_image_command(command):
    with tempfile.TemporaryFile() as output:
        try:
            result = subprocess.run(command, stdout=output, stderr=subprocess.PIPE, timeout=CLIPBOARD_COMMAND_TIMEOUT)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ClipboardImageError(f"Unable to access the Linux clipboard: {error}") from error
        return _read_image_file(output) if result.returncode == 0 else None


def _read_image_file(output):
    size = output.seek(0, SEEK_END)
    if not size:
        return None
    if size > MAX_CLIPBOARD_IMAGE_SIZE:
        raise ClipboardImageError("Clipboard image is larger than 512 MiB")
    output.seek(0)
    return output.read()
