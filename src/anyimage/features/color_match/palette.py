"""Extract up to four representative colors and their area weights from linear RGB.

NumPy adaptation of the Material Color Utilities quantizer and color scoring.
Copyright 2022 Google LLC and 2023 Ansh Dadwal. See licenses/color-palette.txt.
"""

from functools import cache
from itertools import combinations

import numpy as np

from ...common.color_space import linear_rgb_to_oklab, linear_rgb_to_srgb, srgb_to_linear_rgb

MAX_PALETTE_SAMPLES = 16_384
_PALETTE_MERGE_DISTANCE = 0.06

# Quantization uses double precision CIE Lab under D65. Matching uses OKLab.
_SRGB8_TO_LINEAR = srgb_to_linear_rgb(np.arange(256) / 255, dtype=np.float64) * 100
_D65 = np.array([95.047, 100.0, 108.883])
_RGB_TO_XYZ = np.array([
    [.41233895, .35762064, .18051042],
    [.2126, .7152, .0722],
    [.01932141, .11916382, .95034478],
])
_XYZ_TO_RGB = np.array([
    [3.2406, -1.5372, -.4986],
    [-.9689, 1.8758, .0415],
    [.0557, -.2040, 1.0570],
])
_XYZ_TO_CAM16 = np.array([
    [.401288, .650173, -.051461],
    [-.250268, 1.204414, .045854],
    [-.002079, .048952, .953127],
])


def _rgb_to_xyz(rgb):
    # Keep the summation order stable for nearly equidistant dark colors.
    red, green, blue = _SRGB8_TO_LINEAR[rgb].T
    return (
        red[:, None] * _RGB_TO_XYZ[:, 0]
        + green[:, None] * _RGB_TO_XYZ[:, 1]
        + blue[:, None] * _RGB_TO_XYZ[:, 2]
    )


def _rgb_to_lab(rgb):
    xyz = _rgb_to_xyz(rgb) / _D65
    x, y, z = np.where(xyz > 216 / 24389, xyz ** (1 / 3), (24389 / 27 * xyz + 16) / 116).T
    return np.column_stack((116 * y - 16, 500 * (x - y), 200 * (y - z)))


def _lab_to_rgb(lab):
    lightness, a, b = lab.T
    y = (lightness + 16) / 116
    values = np.column_stack((a / 500 + y, y, y - b / 200))
    xyz = np.where(values > 6 / 29, values ** 3, (116 * values - 16) * 27 / 24389) * _D65
    linear = np.clip((xyz @ _XYZ_TO_RGB.T) / 100, 0, 1)
    return np.floor(linear_rgb_to_srgb(linear) * 255 + .5).astype(np.int32)


def _squared_norm(rows):
    return np.einsum("ij,ij->i", rows, rows)


def _wu_seeds(rgb, counts):
    """Split a 5-bit RGB histogram along the cuts that minimize color variance."""
    red, green, blue = (rgb >> 3).T
    bins = (red << 10) | (green << 5) | blue
    population = np.bincount(bins, weights=counts)
    occupied = np.flatnonzero(population)
    coordinates = (occupied[:, None] >> [10, 5, 0]) & 31

    # Each cell stores its count, three channel sums and sum of squared lengths.
    def totals(values):
        return np.bincount(bins, weights=counts * values)[occupied]

    moments = np.column_stack((population[occupied], *(totals(c) for c in rgb.T), totals(_squared_norm(rgb))))
    # Accumulate all three 32-bin histograms in a single bincount per split.
    indices = (coordinates + [0, 32, 64])[:, :, None] * 5 + np.arange(5)
    weights = np.tile(moments, (1, 3))
    boxes = [(np.arange(len(occupied)), moments.sum(axis=0))]
    variances = [0.0]
    for _ in range(1, min(128, len(occupied))):
        index = variances.index(max(variances))
        members, total = boxes[index]
        histogram = np.bincount(indices[members].ravel(), weights[members].ravel(), minlength=3 * 32 * 5)
        left = histogram.reshape(3, 32, 5).cumsum(axis=1).reshape(-1, 5)
        right = total - left
        scores = _squared_norm(left[:, 1:4]) / np.maximum(left[:, 0], 1)
        scores += _squared_norm(right[:, 1:4]) / np.maximum(right[:, 0], 1)
        scores[(left[:, 0] == 0) | (right[:, 0] == 0)] = -1
        split = scores.argmax()
        axis, cut = divmod(split, 32)
        low = coordinates[members, axis] <= cut
        boxes[index] = members[low], left[split]
        boxes.append((members[~low], right[split]))
        variances.append(0.0)
        for child in (index, len(boxes) - 1):
            cells, sums = boxes[child]
            count, r, g, b, squared = sums
            variances[child] = squared - (r * r + g * g + b * b) / count if len(cells) > 1 else 0.0

    sums = np.array([total for _, total in boxes])
    return (sums[:, 1:4] / sums[:, :1]).astype(np.int32)


@cache
def _initial_labels():
    """Reproduce the Windows C runtime sequence on every platform without global RNG state."""
    state = 42688
    labels = []
    for _ in range(MAX_PALETTE_SAMPLES):
        state = (214013 * state + 2531011) & 0xFFFFFFFF
        labels.append((state >> 16) & 0x7FFF)
    return np.asarray(labels, dtype=np.int32)


def _nearest_centers(points, centers):
    """Compare squared distances in blocks, omitting the common point norm."""
    labels = np.empty(len(points), dtype=np.int32)
    costs = _squared_norm(centers)
    directions = -2 * centers.T.copy()
    for start in range(0, len(points), 512):
        block = points[start:start + 512]
        distances = block @ directions
        distances += costs
        labels[start:start + len(block)] = distances.argmin(axis=1)
    return labels


def _weighted_kmeans(points, counts, centers):
    """Refine the Wu seeds, moving a color only when its Lab distance improves by more than 3."""
    size = len(centers)
    labels = _initial_labels()[:len(points)] % size
    weighted = points * counts[:, None]
    lower_bound = np.zeros(len(points))
    for step in range(100):
        current = np.sqrt(_squared_norm(points - centers[labels]))
        check = np.flatnonzero((current > 3) & (current > lower_bound + 3))
        candidates = points[check]
        best = _nearest_centers(candidates, centers)
        distance = np.sqrt(_squared_norm(candidates - centers[best]))
        moved = current[check] - distance > 3
        if step and not moved.any():
            break
        labels[check[moved]] = best[moved]
        population = np.bincount(labels, weights=counts, minlength=size)
        sums = np.column_stack([np.bincount(labels, weights=c, minlength=size) for c in weighted.T])
        updated = sums / np.maximum(population[:, None], 1)
        # No nearest distance can decrease by more than the largest center movement.
        lower_bound[check] = distance
        lower_bound -= np.sqrt(_squared_norm(centers - updated)).max()
        centers = updated
    keep = population > 0
    return _lab_to_rgb(centers[keep]), population[keep]


def _pack_rgb(rgb):
    red, green, blue = rgb.T
    return (red << 16) | (green << 8) | blue


def _quantize(rgb):
    if np.all(rgb == rgb[:, :1]):
        levels, counts = np.unique(rgb[:, 0], return_counts=True)
        return np.repeat(levels[:, None], 3, axis=1), counts

    # Initial cluster assignments follow the first occurrence of each color.
    _, first, counts = np.unique(_pack_rgb(rgb), return_index=True, return_counts=True)
    order = first.argsort()
    colors = rgb[first[order]]
    counts = counts[order]
    seeds = _wu_seeds(colors, counts)
    centers, population = _weighted_kmeans(_rgb_to_lab(colors), counts, _rgb_to_lab(seeds))
    # Multiple centers can round to the same byte color.
    _, first, inverse = np.unique(_pack_rgb(centers), return_index=True, return_inverse=True)
    return centers[first], np.bincount(inverse, weights=population)


def _cam16_hue_chroma(rgb):
    """Evaluate only hue and chroma under the standard D65 viewing conditions."""
    adaptation = [1.02117770275752, .9863077294280124, .9339605082802299]
    cone = (_rgb_to_xyz(rgb) @ _XYZ_TO_CAM16.T) * adaptation
    response = (.3884814537800353 * np.abs(cone) / 100) ** .42
    red, green, blue = (np.sign(cone) * 400 * response / (response + 27.13)).T
    a = (11 * red - 12 * green + blue) / 11
    b = (red + green - 2 * blue) / 9
    hue = np.arctan2(b, a)
    background = 1.0169191804458755
    achromatic = (2 * red + green + .05 * blue) * background
    lightness = (achromatic / 29.980997194447333) ** (.69 * 1.909169568483652)
    eccentricity = .25 * (np.cos(hue + 2) + 3.8)
    t = (50000 / 13) * eccentricity * background * np.hypot(a, b) / (red + green + 1.05 * blue + .305)
    chroma = t ** .9 * (1.64 - .29 ** .18418651851244416) ** .73 * np.sqrt(lightness)
    return np.degrees(hue) % 360, chroma


def _representatives(rgb, counts):
    """Rank colors by nearby hue population and chroma, then relax hue separation."""
    hue, chroma = _cam16_hue_chroma(rgb)
    histogram = np.bincount(hue.astype(int), weights=counts, minlength=360)
    nearby = np.convolve(np.pad(histogram, (15, 14), mode="wrap"), np.ones(30), mode="valid")
    proportion = nearby[np.rint(hue).astype(int) % 360] / (counts.sum() + 1e-5)
    scores = proportion * 70 + (chroma - 48) * np.where(chroma < 48, .1, .3)
    order = np.argsort(-scores, kind="stable")
    difference = np.abs(hue[:, None] - hue)
    difference = np.minimum(difference, 360 - difference)
    limit = min(4, len(rgb))
    for separation in range(90, 14, -1):
        selected = []
        available = np.ones(len(rgb), dtype=bool)
        for index in order:
            if not available[index]:
                continue
            selected.append(index)
            if len(selected) == limit:
                return selected
            available &= difference[index] >= separation
    return selected


def _merge_palette_colors(colors, weights, distances):
    """Merge perceptually close colors while retaining selected representatives."""
    groups = [[index] for index in range(len(colors))]
    while len(groups) > 1:
        distance, first, second = min(
            (float(distances[np.ix_(groups[i], groups[j])].max()), i, j)
            for i, j in combinations(range(len(groups)), 2)
        )
        if distance >= _PALETTE_MERGE_DISTANCE:
            break
        groups[first].extend(groups.pop(second))
    representatives = [max(group, key=lambda index: weights[index]) for group in groups]
    merged_weights = np.asarray([weights[group].sum() for group in groups])
    return colors[representatives], (merged_weights / merged_weights.sum()).astype(np.float32)


def extract_color_palette(rgb):
    """Return representative linear colors and area weights for up to MAX_PALETTE_SAMPLES pixels."""
    srgb = linear_rgb_to_srgb(np.clip(rgb, 0, 1))
    candidates, counts = _quantize(np.rint(srgb * 255).astype(np.int32))
    selected = _representatives(candidates, counts)
    linear = srgb_to_linear_rgb(candidates.astype(np.float32) / 255)
    lab = linear_rgb_to_oklab(linear)
    # Each column represents a selected color. Its own row gives distances to the other representatives.
    squared = np.sum((lab[:, None, :] - lab[selected]) ** 2, axis=2)
    weights = np.bincount(squared.argmin(axis=1), weights=counts, minlength=len(selected))
    return _merge_palette_colors(linear[selected], weights, np.sqrt(squared[selected]))
