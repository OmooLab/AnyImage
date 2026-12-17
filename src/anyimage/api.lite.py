"""Public Python API for Any Image Lite in Blender.

For functions returning a Job, use on_done(job) in the UI or job.wait() in background mode.
"""

from .features.bake_mesh.operators import bake_mesh
from .features.clipboard.operators import paste_clipboard_image
from .features.color_match.operators import match_color_reference, set_color_reference
from .features.cutout.operators import cutout
from .features.frame.operators import frame
from .features.mask import mask
from .features.plane import convert_to_plane
from .features.rectify import rectify
from .features.seamless import create_seamless_group, set_seamless_group
from .features.sequences import clean_unused_sequences, extract_frames, unused_sequences
from .features.world import convert_to_world


__all__ = (
    "paste_clipboard_image", "frame", "mask", "rectify",
    "set_color_reference", "match_color_reference",
    "cutout", "bake_mesh", "convert_to_plane", "convert_to_world",
    "create_seamless_group", "set_seamless_group",
    "extract_frames", "unused_sequences", "clean_unused_sequences",
)
