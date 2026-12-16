"""Palette-anchor chroma transfer with independent quantile lightness matching."""

from typing import NamedTuple

import numpy as np
from materialyoucolor.quantize import QuantizeCelebi
from materialyoucolor.score.score import Score, ScoreOptions

from .color_space import linear_rgb_to_oklab, linear_rgb_to_srgb, oklab_to_linear_rgb, srgb_to_linear_rgb
from .sampling import resample_grid

COLOR_LIMITS = (0.0, 1.0)
LIGHTNESS_LIMITS = (0.0, 1.0)
PREVIEW_MAX_SIZE = 512
_PALETTE_MERGE_DISTANCE = 0.06
_ANALYSIS_SAMPLES = 16_384
_QUANTILES = np.asarray((0.0, 0.02, 0.08, 0.2, 0.5, 0.8, 0.92, 0.98, 1.0))


class ColorReference(NamedTuple):
    """Keep linear palette colors, area weights and lightness quantiles."""

    colors: np.ndarray
    weights: np.ndarray
    lightness: np.ndarray


class ColorMapping(NamedTuple):
    """Chroma anchors and lightness curve shared by preview and full resolution."""

    anchors: np.ndarray
    anchor_delta: np.ndarray
    source_lightness: np.ndarray
    reference_lightness: np.ndarray


class ColorMatch(NamedTuple):
    """Cache original perceptual pixels and independent adjustment fields."""

    rgba: np.ndarray
    lab: np.ndarray
    chroma_delta: np.ndarray
    lightness_delta: np.ndarray | float
    target_float: bool


def resize_rgba_proxy(rgba, max_size=PREVIEW_MAX_SIZE):
    """Resize RGBA pixels to a bounded, aspect-preserving preview."""
    rgba = _require_rgba(rgba)
    height, width = rgba.shape[:2]
    longest = max(height, width)
    if longest <= max_size:
        return rgba.copy()
    scale = max_size / longest
    x = np.linspace(0, width - 1, max(1, round(width * scale)))
    y = np.linspace(0, height - 1, max(1, round(height * scale)))
    return resample_grid(rgba, x, y)


def _extract_color_palette(rgb):
    """Return prominent display colors and area weights from linear RGB samples."""
    srgb = linear_rgb_to_srgb(np.clip(rgb, 0.0, 1.0))
    channels = np.rint(srgb * 255).astype(np.uint32)
    if np.all(channels == channels[:, :1]):
        levels, counts = np.unique(channels[:, 0], return_counts=True)
        populations = dict(zip((0xFF000000 | levels * 0x010101).tolist(), counts.tolist()))
    else:
        populations = QuantizeCelebi(channels.tolist(), 128)
    selected = Score.score(populations, ScoreOptions(desired=4, filter=False))
    candidates = np.asarray(list(populations), dtype=np.uint32)

    def linear_colors(argb):
        channels = (np.asarray(argb, dtype=np.uint32)[:, None] >> (16, 8, 0)) & 255
        values = channels.astype(np.float32) / 255.0
        return srgb_to_linear_rgb(values)

    colors = linear_colors(selected)
    distance = np.sum(
        (linear_rgb_to_oklab(linear_colors(candidates))[:, None, :]
         - linear_rgb_to_oklab(colors)[None, :, :]) ** 2,
        axis=2,
    )
    weights = np.bincount(
        np.argmin(distance, axis=1),
        weights=list(populations.values()),
        minlength=len(colors),
    )
    colors, weights = _merge_palette_colors(colors, weights)
    return colors.astype(np.float32), weights.astype(np.float32)


def _merge_palette_colors(colors, weights):
    """Merge perceptually close colors while retaining selected representatives."""
    lab = linear_rgb_to_oklab(colors)
    distances = np.linalg.norm(lab[:, None, :] - lab[None, :, :], axis=2)
    groups = [[index] for index in range(len(colors))]
    while len(groups) > 1:
        distance, first, second = min(
            (
                (float(distances[np.ix_(groups[first], groups[second])].max()), first, second)
                for first in range(len(groups))
                for second in range(first + 1, len(groups))
            ),
        )
        if distance >= _PALETTE_MERGE_DISTANCE:
            break
        groups[first].extend(groups.pop(second))
    representatives = [max(group, key=lambda index: weights[index]) for group in groups]
    merged_weights = np.asarray([weights[group].sum() for group in groups])
    return colors[representatives], merged_weights / merged_weights.sum()


def prepare_color_reference(rgba):
    """Sample by opacity once for both the display palette and HDR lightness."""
    pixels = _require_rgba(rgba).reshape(-1, 4)
    alpha = np.clip(pixels[:, 3], 0.0, 1.0)
    cumulative = np.cumsum(alpha, dtype=np.float64)
    if cumulative[-1] <= 1e-8:
        raise ValueError("The color reference contains no visible pixels")
    count = min(len(pixels), _ANALYSIS_SAMPLES)
    positions = (np.arange(count) + 0.5) * cumulative[-1] / count
    samples = pixels[np.searchsorted(cumulative, positions), :3]
    colors, weights = _extract_color_palette(samples)
    lightness = linear_rgb_to_oklab(samples)[:, 0]
    return ColorReference(
        colors, weights.astype(np.float64),
        np.quantile(lightness, _QUANTILES, method="hazen"),
    )


def _palette_flow(cost, supply, demand):
    """Match up to four colors per palette by successive shortest paths."""
    rows, columns = cost.shape
    source = rows + columns
    sink = source + 1
    residual = np.zeros((sink + 1, sink + 1))
    residual[source, :rows] = supply
    residual[:rows, rows:source] = 1.0
    residual[rows:source, sink] = demand
    # Integer costs keep forward and reverse path sums exact for nearly tied colors.
    cost = np.rint(cost * 1e12)
    price = np.zeros_like(residual)
    price[:rows, rows:source] = cost
    price[rows:source, :rows] = -cost.T

    remaining = residual[source].sum()
    while remaining > 1e-12:
        # Reverse edges let a cheaper match displace an earlier assignment.
        edges = [(i, j, price[i, j]) for i, j in zip(*np.nonzero(residual > 1e-15))]
        distance = [np.inf] * len(residual)
        distance[source] = 0.0
        previous = [None] * len(residual)
        for _ in range(len(residual) - 1):
            changed = False
            for i, j, weight in edges:
                candidate = distance[i] + weight
                if candidate < distance[j]:
                    previous[j], distance[j] = i, candidate
                    changed = True
            if not changed:
                break

        path = []
        j = sink
        while j != source:
            i = previous[j]
            if i is None or len(path) >= len(residual) - 1:
                raise RuntimeError("Unable to match color palette anchors")
            path.append((i, j))
            j = i
        amount = min(residual[i, j] for i, j in path)
        remaining -= amount
        for i, j in path:
            residual[i, j] -= amount
            residual[j, i] += amount
    return residual[rows:source, :rows].T


def _transport_palette(anchors, weights, reference):
    reference_anchors = linear_rgb_to_oklab(reference.colors)
    count, reference_count = len(anchors), len(reference_anchors)
    weights = np.asarray(weights, dtype=np.float64)
    weights = weights / weights.sum()
    reference_weights = np.asarray(reference.weights, dtype=np.float64)
    reference_weights = reference_weights / reference_weights.sum()
    source_chroma = anchors[:, 1:]
    reference_chroma = reference_anchors[:, 1:]
    source_mean = weights @ source_chroma
    reference_mean = reference_weights @ reference_chroma
    cost = np.sum(
        ((source_chroma - source_mean)[:, None, :]
         - (reference_chroma - reference_mean)[None, :, :]) ** 2, axis=2,
    )
    source_rank = np.argsort(np.argsort(anchors[:, 0])) / max(count - 1, 1)
    reference_rank = np.argsort(np.argsort(reference_anchors[:, 0])) / max(reference_count - 1, 1)
    cost += 0.015 * (source_rank[:, None] - reference_rank[None, :]) ** 2
    mapped = _palette_flow(cost, weights, reference_weights) @ reference_chroma
    return (mapped / np.maximum(weights[:, None], 1e-8) - source_chroma).astype(np.float32)


def build_color_mapping(reference, target_rgba):
    """Sample the original target to determine chroma and lightness transfer."""
    pixels = _require_rgba(target_rgba).reshape(-1, 4)
    indices = np.linspace(0, len(pixels) - 1, min(len(pixels), _ANALYSIS_SAMPLES), dtype=np.intp)
    samples = pixels[indices, :3]
    colors, weights = _extract_color_palette(samples)
    anchors = linear_rgb_to_oklab(colors)
    delta = _transport_palette(anchors, weights, reference)
    lightness = np.quantile(linear_rgb_to_oklab(samples)[:, 0], _QUANTILES, method="hazen")
    keep = np.concatenate(([True], np.diff(lightness) > 1e-6))
    return ColorMapping(anchors, delta, lightness[keep], reference.lightness[keep])


def _lightness_delta(values, source, destination):
    """Interpolate increasing quantiles with PCHIP and preserve offsets outside the range."""
    if len(source) == 1:
        return np.full_like(values, destination[0] - source[0])
    width = np.diff(source)
    slope = np.diff(destination) / width
    tangent = np.zeros_like(source)
    if len(slope) == 1:
        tangent.fill(slope[0])
    else:
        # Flat quantile intervals keep zero tangents at both ends.
        i = np.flatnonzero((slope[:-1] > 0) & (slope[1:] > 0))
        left = 2 * width[i + 1] + width[i]
        right = width[i + 1] + 2 * width[i]
        tangent[i + 1] = (left + right) / (left / slope[i] + right / slope[i + 1])
        for end, neighbor in ((0, 1), (-1, -2)):
            change = (slope[end] - slope[neighbor]) / (width[end] + width[neighbor])
            tangent[end] = max(0, slope[end] + width[end] * change)

    cubic = (tangent[:-1] + tangent[1:] - 2 * slope) / width**2
    quadratic = (3 * slope - 2 * tangent[:-1] - tangent[1:]) / width
    flat = values.reshape(-1)
    delta = np.empty_like(flat)
    chunk_size = 16_384
    for start in range(0, len(flat), chunk_size):
        block = flat[start:start + chunk_size].astype(np.float64)
        np.clip(block, source[0], source[-1], out=block)
        index = np.zeros(len(block), dtype=np.intp)
        for knot in source[1:-1]:
            index += block > knot
        t = block - source[index]
        mapped = ((cubic[index] * t + quadratic[index]) * t + tangent[index]) * t + destination[index]
        delta[start:start + len(block)] = mapped - block
    return delta.reshape(values.shape)


def build_color_match(mapping, target_rgba, *, target_float=False, match_lightness=True):
    """Evaluate a color mapping on the supplied pixels."""
    rgba = _require_rgba(target_rgba)
    anchors = mapping.anchors
    lab = linear_rgb_to_oklab(rgba[..., :3])
    flat = lab.reshape(-1, 3)
    chroma_delta = np.empty((len(flat), 2), dtype=np.float32)
    chunk_size = 65_536

    for start in range(0, len(flat), chunk_size):
        chunk = flat[start:start + chunk_size]
        # Each row holds one anchor's distances across the pixel block.
        lightness, a, b = chunk.T
        distance = (a - anchors[:, 1:2]) ** 2 + (b - anchors[:, 2:3]) ** 2
        distance += 0.1 * (lightness - anchors[:, 0:1]) ** 2
        distance -= distance.min(axis=0)
        membership = np.exp(-distance / (2 * 0.085**2))
        membership /= membership.sum(axis=0)
        chroma_delta[start:start + len(chunk)] = membership.T @ mapping.anchor_delta

    lightness_delta = 0.0
    if match_lightness:
        lightness_delta = _lightness_delta(lab[..., 0], mapping.source_lightness, mapping.reference_lightness)
    return ColorMatch(
        rgba, lab, chroma_delta.reshape(lab.shape[:2] + (2,)),
        lightness_delta, target_float,
    )


def apply_color_match(match, *, color=0.5, lightness=0.0):
    """Mix chroma and lightness independently, preserving original Alpha."""
    if not np.isfinite((color, lightness)).all():
        raise ValueError("Color and lightness must be finite")
    color = float(np.clip(color, *COLOR_LIMITS))
    lightness = float(np.clip(lightness, *LIGHTNESS_LIMITS))
    if color == 0.0 and lightness == 0.0:
        return match.rgba.copy()
    lab = match.lab.copy()
    if color:
        lab[..., 1] += color * match.chroma_delta[..., 0]
        lab[..., 2] += color * match.chroma_delta[..., 1]
    if lightness:
        lab[..., 0] += lightness * match.lightness_delta
    rgb = oklab_to_linear_rgb(lab)
    if not match.target_float:
        np.clip(rgb, 0.0, 1.0, out=rgb)
    result = np.empty_like(match.rgba)
    result[..., :3] = rgb
    result[..., 3] = match.rgba[..., 3]
    return result


def _require_rgba(rgba):
    rgba = np.asarray(rgba, dtype=np.float32)
    if rgba.ndim != 3 or rgba.shape[2] != 4 or min(rgba.shape[:2]) <= 0:
        raise ValueError("Color matching requires a non-empty RGBA image")
    if not np.isfinite(rgba).all():
        raise ValueError("Color matching requires finite RGBA pixels")
    return rgba
