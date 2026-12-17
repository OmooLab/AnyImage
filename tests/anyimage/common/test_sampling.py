"""Check interpolation against the original sampling conventions."""

import numpy as np
from scipy import ndimage

from anyimage.features.color_match.matching import resize_rgba_proxy
from anyimage.common.projective_image import sample_rgba
from anyimage.features.cutout.geometry import build_reference_mask


def test_projective_samples_preserve_hdr_edges_and_reject_invalid_coordinates():
    rng = np.random.default_rng(32)
    pixels = rng.uniform(-1, 5, (37, 48, 4)).astype(np.float32)[::-1]
    points = rng.uniform([0, 0], [48, 37], (130, 151, 2))
    points[0, :2] = [(0, 0), (48, 37)]
    coords = points.transpose(2, 0, 1)[::-1] - 0.5
    expected = np.stack([
        ndimage.map_coordinates(channel, coords, order=1, mode="nearest", output=np.float64)
        for channel in pixels.transpose(2, 0, 1)
    ], axis=-1)
    np.testing.assert_allclose(sample_rgba(pixels, points), expected, atol=1e-12)
    assert not sample_rgba(pixels, [(-1, 5), (48.1, 4), (np.nan, 1), (2, np.inf)]).any()


def test_preview_aligns_endpoints_while_depth_mask_aligns_pixel_centers():
    pixels = np.random.default_rng(42).random((73, 137, 4), dtype=np.float32)
    proxy = resize_rgba_proxy(pixels, max_size=53)
    expected = ndimage.zoom(pixels, (28 / 73, 53 / 137, 1), order=1, mode="nearest")
    np.testing.assert_allclose(proxy, expected, atol=1e-7)
    alpha = np.ascontiguousarray(pixels[..., 3])
    scaled = ndimage.zoom(alpha, (331 / 73, 273 / 137), order=1, mode="nearest", grid_mode=True)
    np.testing.assert_array_equal(build_reference_mask(alpha, (273, 331), 0.5), scaled >= 0.5)
