"""Public Python API for Any Image in Blender.

For functions returning a Job, use on_done(job) in the UI or job.wait() in background mode.
"""

from .features.ai_setup import download_model, download_required_models, setup_ai_server, unload_models
from .features.bake_mesh.operators import bake_mesh
from .features.clipboard.operators import paste_clipboard_image
from .features.color_match.operators import match_color_reference, set_color_reference
from .features.cutout.ai_operators import cutout
from .features.depth_plane import convert_to_depth_plane, convert_to_relief_plane
from .features.frame.operators import frame
from .features.mask import mask
from .features.panorama import convert_to_panorama
from .features.plane import convert_to_plane
from .features.rectify import rectify
from .features.remove_background import remove_background
from .features.seamless import create_seamless_group, set_seamless_group
from .features.sequences import clean_unused_sequences, extract_frames, unused_sequences
from .features.upscale import upscale
from .features.world import convert_to_world
from .runtime import ai_status


__all__ = (
    "paste_clipboard_image", "frame", "mask", "rectify",
    "set_color_reference", "match_color_reference",
    "cutout", "bake_mesh", "convert_to_plane", "convert_to_world",
    "create_seamless_group", "set_seamless_group",
    "extract_frames", "unused_sequences", "clean_unused_sequences",
    "remove_background", "upscale",
    "convert_to_depth_plane", "convert_to_relief_plane", "convert_to_panorama",
    "ai_status", "setup_ai_server", "download_model", "download_required_models", "unload_models",
)
