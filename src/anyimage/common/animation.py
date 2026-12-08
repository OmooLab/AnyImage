"""External media and Blender playback settings."""

import re
import shutil
from contextlib import contextmanager
from pathlib import Path

import bpy

from .image import MOVIE_EXTENSIONS, ImageFormat, image_base_name, image_rgba, image_user_settings, is_animated_image, owner_image, playback_frame, set_edit_settings


def media_path(image):
    if not getattr(image, "filepath", ""):
        raise ValueError("Animated image requires a readable external file")
    path = Path(bpy.path.abspath(image.filepath, library=image.library))
    if not path.is_file():
        raise ValueError("Animated image requires a readable external file")
    return path.resolve()


def image_size(image):
    if getattr(image, "source", None) != "SEQUENCE":
        return tuple(getattr(image, "size", (0, 0)))
    path = media_path(image)
    if path.suffix.lower() == ".exr":
        if all(image.size):
            return tuple(image.size)
        try:
            reader = bpy.data.images.load(str(path), check_existing=False)
        except RuntimeError as error:
            raise ValueError("Cannot read the sequence frame") from error
        try:
            return tuple(reader.size)
        finally:
            bpy.data.images.remove(reader)
    from PIL import Image

    try:
        with Image.open(path) as frame:
            return frame.size
    except OSError as error:
        raise ValueError("Cannot read the sequence frame") from error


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


def animation_needs_save(operator, image):
    if is_animated_image(image) and not bpy.data.is_saved:
        operator.report({"WARNING"}, "Save the Blender file before processing a video or image sequence")
        return True
    return False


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
    if not match or path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp", ".exr"}:
        raise ValueError("Expected a numbered PNG, JPEG, WebP or EXR sequence")
    digits = len(match.group())
    prefix = path.stem[:-digits]
    numbers = [int(p.stem[-digits:]) for p in path.parent.iterdir()
               if p.suffix == path.suffix and p.stem[:-digits] == prefix
               and len(p.stem) == len(path.stem) and p.stem[-digits:].isdecimal()]
    return min(numbers), max(numbers), digits


def animation_source(image, owner, *, size=None):
    path = media_path(image)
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
    if digits and image.name == path.name:
        name = path.stem[:-digits].rstrip("._-") or path.stem
    return dict(name=bpy.path.clean_name(name), path=str(path), digits=digits, start=start, count=count,
                size=list(size or image_size(image)), format=ImageFormat(expected_space, image.alpha_mode, linear),
                playback=playback, refresh=owner.image_user.use_auto_refresh)


def result_playback(owner, source):
    """Validate the source and loop the actual output range at the original scene start."""
    image = owner_image(owner)
    if (image_user_settings(owner) != source["playback"] or owner.image_user.use_auto_refresh != source["refresh"]
            or str(media_path(image)) != source["path"]
            or image.alpha_mode != source["format"].alpha_mode
            or image.colorspace_settings.name != source["format"].color_space):
        raise RuntimeError("The source media or playback settings changed")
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


def media_frames(source):
    if source["digits"]:
        for index in range(source["count"]):
            with sequence_frame(source, index) as image:
                rgba = image_rgba(image)
            yield rgba
    else:
        yield from movie_frames(source)


def movie_frames(source):
    """Decode the selected frames on a disposable Blender Image, one per iteration."""
    reader = bpy.data.images.load(source["path"], check_existing=False)
    try:
        width, height = source["size"]
        if reader.source != "MOVIE" or tuple(reader.size) != (width, height) or reader.is_float:
            raise ValueError("Expected a readable SDR movie")
        for index in range(source["count"]):
            number = source["start"] + index
            # A same-size scale selects the requested buffer and marks it dirty.
            reader.scale(width, height, frame=number)
            pixels = image_rgba(reader)
            reader.buffers_free()
            yield pixels
    finally:
        bpy.data.images.remove(reader)


def commit_sequence(target, first, timing, *, show_alpha=False):
    image = bpy.data.images.load(str(first), check_existing=False)
    try:
        image.filepath_raw = bpy.path.relpath(str(first))
        image.source = "SEQUENCE"
        set_edit_settings(image, target.image)
    except Exception:
        bpy.data.images.remove(image)
        raise
    target.commit(image, timing=timing, show_alpha=show_alpha)


@contextmanager
def sequence_output(source, operation=None, *, extension):
    """Prune obsolete frames only after committing the new sequence."""
    name = source["name"]
    directory = Path(bpy.data.filepath).with_name("AnyImage") / (f"{name}_{operation}" if operation else name)
    try:
        directory.mkdir(parents=True)
        created = True
    except FileExistsError:
        if not directory.is_dir():
            raise
        created = False
    try:
        yield directory
    except BaseException:
        if created:
            shutil.rmtree(directory)
        raise

    if not created:
        keep = {sequence_path(directory, source, i, extension) for i in range(source["count"])}
        for path in directory.iterdir():
            if path in keep or not re.fullmatch(r"frame\.[0-9]{4,}\.(png|exr)", path.name):
                continue
            if path.is_file():
                try:
                    path.unlink()
                except OSError as error:
                    print(f"Any Image: Could not remove old frame {path}: {error}")


def sequence_path(directory, source, index, extension):
    start = source["start"]
    padding = max(4, len(str(start + source["count"] - 1)))
    return directory / f"frame.{start + index:0{padding}d}.{extension}"
