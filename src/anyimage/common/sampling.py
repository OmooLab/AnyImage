"""Bilinear image sampling in pixel-center coordinates."""

import numpy as np


_BLOCK_VALUES = 65_536


def bilinear_axis(coordinates, size):
    positions = np.clip(coordinates, 0, size - 1)
    lower = positions.astype(np.intp)
    return lower, np.minimum(lower + 1, size - 1), positions - lower


def _sample_block(pixels, x, y):
    height, width, channels = pixels.shape
    x0, x1, dx = bilinear_axis(x, width)
    y0, y1, dy = bilinear_axis(y, height)

    def gather(row, column):
        # Blender buffers may be flipped views. Avoid copying the whole image.
        if not pixels.flags.c_contiguous:
            return pixels[row, column]
        indices = row * width + column
        if channels == 1:
            return pixels.ravel()[indices][..., None]
        return pixels.reshape(-1, channels).take(indices, axis=0)

    def sample_row(row):
        left = gather(row, x0).astype(np.float64)
        left += (gather(row, x1) - left) * dx[..., None]
        return left

    top, bottom = sample_row(y0), sample_row(y1)
    return top + (bottom - top) * dy[..., None]


def sample_bilinear(pixels, x, y):
    """Sample paired coordinates, clamping to the nearest edge."""
    result = np.empty((len(x), pixels.shape[2]), dtype=np.float64)
    size = _BLOCK_VALUES // pixels.shape[2]
    for start in range(0, len(x), size):
        block = slice(start, start + size)
        result[block] = _sample_block(pixels, x[block], y[block])
    return result


def resample_grid(pixels, x, y):
    """Sample the Cartesian product of column and row positions."""
    result = np.empty((len(y), len(x), pixels.shape[2]), dtype=np.float32)
    rows = max(1, _BLOCK_VALUES // (len(x) * pixels.shape[2]))
    for start in range(0, len(y), rows):
        block = slice(start, start + rows)
        result[block] = _sample_block(pixels, x, y[block, None])
    return result
