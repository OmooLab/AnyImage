"""External media and Blender playback settings."""

import re
from contextlib import contextmanager
from pathlib import Path

import bpy

from .hdr_image import save_hdr_image
from .image import (
    MOVIE_EXTENSIONS, ImageFormat, byte_pixels, image_base_name, image_rgba, image_size, image_user_settings,
    is_animated_image, media_path, owner_image, playback_frame, set_edit_settings,
)

SEQUENCE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".exr"}
SEQUENCE_MARKER = ".anyimage"
session_sequences = set()


@contextmanager
def current_frame(owner):
    """Read the displayed frame without changing the owner's image or playback."""
    image = owner_image(owner)
    if not is_animated_image(image):
        yield image
        return

    path = media_path(image)
    user = owner.image_user
    number = playback_frame(image_user_settings(owner))
    if not user.use_auto_refresh and user.frame_current > 0:
        number = user.frame_current
    if image.source == "SEQUENCE":
        match = re.search(r"[0-9]+$", path.stem)
        if not match:
            raise ValueError("Expected a numbered image sequence")
        digits = len(match.group())
        path = path.with_stem(path.stem[:-digits] + f"{number:0{digits}d}")
    with frame_reader(path, ImageFormat.capture(image)) as reader:
        if image.source == "MOVIE":
            if not 1 <= number <= reader.frame_duration:
                raise ValueError(f"Cannot read movie frame {number}")
            reader.scale(*reader.size, frame=number)
        yield reader


@contextmanager
def frame_reader(path, fmt):
    """Load a temporary frame with the source color and alpha settings."""
    try:
        reader = bpy.data.images.load(str(path), check_existing=False)
    except RuntimeError as error:
        raise ValueError(f"Cannot read frame: {path}") from error
    try:
        if fmt.color_space:
            reader.colorspace_settings.name = fmt.color_space
        reader.alpha_mode = fmt.alpha_mode
        if not all(reader.size):
            raise ValueError(f"Cannot read frame: {path}")
        yield reader
    finally:
        bpy.data.images.remove(reader)


def frame_range(first, last, offset, duration):
    """Fit the requested length inside the source, shifting back at the tail."""
    span = last - first + 1
    if span < 1:
        raise ValueError("Animated image has no frames")
    count = min(duration, span) if duration > 0 else span
    return max(first, min(1 + offset, last - count + 1)), count


SAVE_REQUIRED = "Save the Blender file before processing a video or image sequence"


def animation_needs_save(operator, image):
    if is_animated_image(image) and not bpy.data.is_saved:
        operator.report({"WARNING"}, SAVE_REQUIRED)
        return True
    return False


def sequence_input_ready(operator, image, *, selected_movies=False):
    """Check the project and offer frame extraction before starting a batch tool."""
    if animation_needs_save(operator, image):
        return False
    if getattr(image, "source", None) == "MOVIE":
        bpy.ops.anyimage.extract_frames(
            "INVOKE_DEFAULT", True, tool_label=operator.bl_label, selected_movies=selected_movies,
        )
        return False
    return True


def validate_playback(owner):
    data = owner.id_data.animation_data
    if data:
        paths = {owner.image_user.path_from_id(name) for name in
                 ("frame_start", "frame_offset", "frame_duration", "use_cyclic")}
        curves = list(data.drivers)
        if data.action:
            for layer in data.action.layers:
                for strip in layer.strips:
                    for bag in strip.channelbags:
                        if bag.slot == data.action_slot:
                            curves.extend(bag.fcurves)
        if any(curve.data_path in paths for curve in curves):
            raise ValueError("Animated playback settings are not supported")


def sequence_range(path):
    match = re.search(r"[0-9]+$", path.stem)
    if not match or path.suffix.lower() not in SEQUENCE_EXTENSIONS:
        raise ValueError("Expected a numbered PNG, JPEG, WebP or EXR sequence")
    digits = len(match.group())
    prefix = path.stem[:-digits]
    numbers = [int(p.stem[-digits:]) for p in path.parent.iterdir()
               if p.suffix == path.suffix and p.stem[:-digits] == prefix
               and len(p.stem) == len(path.stem) and p.stem[-digits:].isdecimal()]
    return min(numbers), max(numbers), digits


def animation_source(image, owner, *, size=None):
    path = media_path(image)
    if not bpy.data.is_saved:
        raise ValueError(SAVE_REQUIRED)
    session_sequences.add(path.parent)
    playback = image_user_settings(owner)
    _, offset, duration, _ = playback
    linear = image.source == "SEQUENCE" and path.suffix.lower() == ".exr"
    expected_space = "Linear Rec.709" if linear else "sRGB"
    if (image.is_dirty or (image.is_float and not linear) or image.packed_file
            or image.colorspace_settings.name != expected_space):
        raise ValueError("Expected external sRGB media or a Linear Rec.709 EXR sequence")
    if image.alpha_mode not in {"STRAIGHT", "NONE", "PREMUL"}:
        raise ValueError("Unsupported animated image alpha mode")
    validate_playback(owner)
    if image.source == "SEQUENCE":
        first, last, digits = sequence_range(path)
    elif path.suffix.lower() in MOVIE_EXTENSIONS:
        first, last, digits = 1, image.frame_duration, 0
    else:
        raise ValueError("Unsupported video format")
    start, count = frame_range(first, last, offset, duration)
    name = image_base_name(image)
    if digits and Path(image.name).suffix.lower() in SEQUENCE_EXTENSIONS:
        name = re.sub(r"[._-]*[0-9]+$", "", name) or name
    return dict(project=bpy.data.filepath, name=bpy.path.clean_name(name), path=str(path), digits=digits, start=start, count=count,
                size=list(size or image_size(image)), format=ImageFormat(expected_space, image.alpha_mode, linear),
                playback=playback, refresh=owner.image_user.use_auto_refresh)


def result_playback(owner, source):
    """Validate the source and loop the actual output range at the original scene start."""
    image = owner_image(owner)
    if Path(bpy.data.filepath) != Path(source["project"]):
        raise RuntimeError(f"{image.name}: Blender project path changed")
    if media_path(image) != Path(source["path"]):
        raise RuntimeError(f"{image.name}: source media path changed")
    fields = ("Frame Start", "Offset", "Frames", "Cyclic")
    for field, before, current in zip(fields, source["playback"], image_user_settings(owner)):
        if current != before:
            raise RuntimeError(f"{image.name}: {field} changed from {before} to {current}")
    if owner.image_user.use_auto_refresh != source["refresh"]:
        raise RuntimeError(f"{image.name}: Auto Refresh changed")
    if image.alpha_mode != source["format"].alpha_mode:
        raise RuntimeError(f"{image.name}: alpha mode changed")
    if image.colorspace_settings.name != source["format"].color_space:
        raise RuntimeError(f"{image.name}: color space changed")
    return owner.image_user.frame_start, source["start"] - 1, source["count"], True


def frame_path(source, index):
    path = Path(source["path"])
    digits = source["digits"]
    number = source["start"] + index
    return path.with_stem(path.stem[:-digits] + f"{number:0{digits}d}")


@contextmanager
def sequence_frame(source, index):
    """Read a single file with the same Blender interpretation as the sequence."""
    path = frame_path(source, index)
    with frame_reader(path, source["format"]) as image:
        if list(image.size) != source["size"]:
            raise ValueError(f"Unexpected frame size: {path}")
        yield image


def sequence_source(image, owner, *, size=None):
    if image.source == "MOVIE":
        raise ValueError("Extract Frames before processing a video")
    if image.source == "SEQUENCE":
        return animation_source(image, owner, size=size)


def sequence_pixels(source, indices=None):
    if indices is None:
        indices = range(source["count"])
    for index in indices:
        with sequence_frame(source, index) as image:
            rgba = image_rgba(image)
        yield rgba


def movie_frames(source):
    """Decode the playback range on a disposable Blender Image, one frame at a time."""
    reader = bpy.data.images.load(source["path"], check_existing=False)
    try:
        width, height = source["size"]
        if reader.source != "MOVIE" or tuple(reader.size) != (width, height) or reader.is_float:
            raise ValueError("Expected a readable SDR movie")
        for index in range(source["count"]):
            number = source["start"] + index
            # A same-size scale selects the requested buffer and marks it dirty.
            reader.scale(width, height, frame=number)
            pixels = byte_pixels(image_rgba(reader))
            reader.buffers_free()
            yield pixels
    finally:
        bpy.data.images.remove(reader)


def load_sequence(first, source_image):
    image = bpy.data.images.load(str(first), check_existing=False)
    try:
        image.filepath_raw = bpy.path.relpath(str(first))
        image.source = "SEQUENCE"
        set_edit_settings(image, source_image)
    except Exception:
        bpy.data.images.remove(image)
        raise
    return image


def save_frames(target, source, frames, operation=None, *, show_alpha=False, progress_label="Saving frames"):
    """Save byte RGBA or linear float frames and commit the completed sequence."""
    from PIL import Image

    count = source["count"]
    target.validate_binding()
    result_playback(target.owner, source)
    label = bpy.app.translations.pgettext_iface(progress_label)
    linear = source["format"].is_float
    extension = "exr" if linear else "png"
    with sequence_output(source, operation, extension=extension) as paths:
        for index, (path, pixels) in enumerate(zip(paths, frames, strict=True)):
            if linear:
                save_hdr_image(pixels, path)
            else:
                Image.fromarray(pixels).save(path, compress_level=1)
            yield (index + 1) / count, f"{label} {index + 1}/{count}"
        target.validate_binding()
        timing = result_playback(target.owner, source)
        target.commit(load_sequence(paths[0], target.image), timing=timing, show_alpha=show_alpha)


def sequence_manifest(project, paths):
    """Identify the owning project and exact frame names without trusting paths from disk."""
    return "\n".join([project.name, *sorted(path.name for path in paths)]).encode()


def referenced_sequences():
    """Include images, linked data and video editor strips across all scenes."""
    return {Path(path).parent for path in bpy.utils.blend_paths(absolute=True) if path}


def start_sequence_session(_filepath):
    """Protect the initial project state and all subsequent outputs until reload."""
    session_sequences.clear()
    if bpy.data.is_saved:
        session_sequences.update(referenced_sequences())


start_sequence_session._bpy_persistent = True


@contextmanager
def sequence_output(source, operation=None, *, extension):
    """Reserve a fresh directory so undo and redo can reuse earlier files."""
    project = Path(source["project"])
    root = project.with_name("AnyImage")
    root.mkdir(exist_ok=True)
    name = source["name"]
    base = f"{name}_{operation}" if operation else name
    if not base or base in {".", ".."} or Path(base).name != base:
        raise ValueError("Invalid sequence name")
    directory = root / base
    version = 0
    while True:
        try:
            directory.mkdir()
            break
        except FileExistsError:
            version += 1
            directory = root / f"{base}.{version:03d}"

    start, count = source["start"], source["count"]
    padding = max(4, len(str(start + count - 1)))
    paths = [directory / f"frame.{number:0{padding}d}.{extension}" for number in range(start, start + count)]
    marker = directory / SEQUENCE_MARKER
    session_sequences.add(directory)
    try:
        marker.write_bytes(sequence_manifest(project, paths))
        yield paths
    except BaseException:
        for path in paths:
            path.unlink(missing_ok=True)
        marker.unlink(missing_ok=True)
        directory.rmdir()
        session_sequences.discard(directory)
        raise
