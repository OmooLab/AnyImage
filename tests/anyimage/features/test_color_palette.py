"""Representative color selection and area weights for linear RGB samples."""

import numpy as np
import pytest

from anyimage.features.color_match.palette import extract_color_palette
from anyimage.common.color_space import srgb_to_linear_rgb


@pytest.mark.parametrize("levels", [16, 256])
def test_neutral_gradient_stays_neutral(levels):
    rgb = np.repeat(np.linspace(0, 1, levels)[:, None], 3, axis=1)
    colors, weights = extract_color_palette(rgb)
    np.testing.assert_array_equal(np.ptp(colors, axis=1), 0)
    np.testing.assert_allclose(weights.sum(), 1)


def test_palette_selects_distinct_colors_close_to_source():
    rgb = np.array([
        [.5, .08, .12], [.53, .09, .13], [.04, .35, .48],
        [.08, .5, .12], [.65, .5, .05], [.15, .08, .4],
    ], dtype=np.float32)
    colors, weights = extract_color_palette(rgb)
    assert 3 <= len(colors) <= 4
    np.testing.assert_allclose(weights.sum(), 1)
    for color in colors:
        assert np.min(np.linalg.norm(rgb - color, axis=1)) < .04


def test_close_dark_colors_keep_the_dominant_color_and_a_small_accent():
    rgb = srgb_to_linear_rgb(np.array([[16, 24, 16], [24, 16, 24], [255, 0, 0]]) / 255)
    colors, weights = extract_color_palette(np.repeat(rgb, [12, 7, 1], axis=0))
    np.testing.assert_array_equal(colors, rgb[[0, 2]])
    np.testing.assert_allclose(weights, [.95, .05])
