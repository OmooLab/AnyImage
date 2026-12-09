"""Selection values, serialization, rasterization, and composition."""

import json
from dataclasses import dataclass, field

import numpy as np


class ImageEditWarning(ValueError):
    pass


def visible_pixel_bounds(mask):
    """Return exclusive right/bottom pixel bounds, or None for an empty mask."""
    rows = np.flatnonzero(mask.any(axis=1))
    if not rows.size:
        return None
    columns = np.flatnonzero(mask.any(axis=0))
    return int(columns[0]), int(rows[0]), int(columns[-1]) + 1, int(rows[-1]) + 1


@dataclass(frozen=True)
class SelectionPath:
    points: tuple[tuple[float, float], ...]
    bounds: tuple[int, int, int, int] = field(init=False)

    def __post_init__(self):
        points = tuple((float(x), float(y)) for x, y in self.points)
        object.__setattr__(self, "bounds", selection_path_bounds(points))
        object.__setattr__(self, "points", points)

    def to_json(self):
        return json.dumps({"points": self.points}, separators=(",", ":"))

    @classmethod
    def from_json(cls, value):
        data = json.loads(value)
        if not isinstance(data, dict) or set(data) != {"points"}:
            raise ValueError("The Selection Path data is invalid")
        return cls(points=data["points"])


@dataclass(frozen=True)
class SelectionMask:
    values: np.ndarray
    bounds: tuple[int, int, int, int]

    def __post_init__(self):
        values = np.asarray(self.values, dtype=np.float32)
        bounds = tuple(int(value) for value in self.bounds)
        if values.ndim != 2:
            raise ValueError("The selection mask must be two-dimensional")
        if len(bounds) != 4:
            raise ValueError("The selection bounds are invalid")
        left, top, right, bottom = bounds
        if right <= left or bottom <= top:
            raise ValueError("The selection bounds are empty")
        if values.shape != (bottom - top, right - left):
            raise ValueError("The selection mask does not match its bounds")
        if not np.isfinite(values).all():
            raise ValueError("The selection mask contains invalid values")
        object.__setattr__(self, "values", np.clip(values, 0.0, 1.0))
        object.__setattr__(self, "bounds", bounds)

    def region_in(self, canvas):
        """Return matching views of the canvas and the mask where they overlap."""
        left, top, right, bottom = self.bounds
        region = canvas[max(0, top):max(0, bottom), max(0, left):max(0, right)]
        height, width = region.shape
        x, y = max(0, -left), max(0, -top)
        return region, self.values[y:y + height, x:x + width]


def selection_path_bounds(points):
    points = np.asarray(points, dtype=np.float64)
    if points.ndim != 2 or points.shape[0] < 3 or points.shape[1] != 2:
        raise ValueError("The selection does not define a valid image path")
    if not np.isfinite(points).all():
        raise ValueError("The selection contains invalid image coordinates")
    left, top = map(int, np.floor(points.min(axis=0)))
    right, bottom = map(int, np.ceil(points.max(axis=0)))
    if right <= left or bottom <= top:
        raise ValueError("The selection does not define a valid image area")
    return left, top, right, bottom


def _rasterize_path(bounds, points):
    left, top, right, bottom = bounds
    width = right - left
    height = bottom - top
    points = np.asarray(points, dtype=np.float64)
    y = np.arange(top, bottom, dtype=np.float64) + 0.5
    changes = np.zeros((height, width + 1), dtype=np.int16)
    for i, (x1, y1) in enumerate(points):
        x0, y0 = points[i - 1]
        rows = np.flatnonzero((y1 > y) != (y0 > y))
        if not len(rows):
            continue
        edge_x = (x0 - x1) * (y[rows] - y1) / (y0 - y1) + x1
        ends = np.ceil(edge_x - left - 0.5).astype(np.int64)
        # A closed path starts with zero winding. Each edge crosses a row at most once.
        changes[rows, np.clip(ends, 0, width)] += 1 if y0 > y1 else -1
    changes.cumsum(axis=1, dtype=np.int16, out=changes)
    return changes[:, :width] != 0


def _antialias_mask(mask):
    values = np.asarray(mask, dtype=np.float32)
    kernel = np.asarray((0.029, 0.235, 0.472, 0.235, 0.029), dtype=np.float32)
    radius = len(kernel) // 2
    # Transpose after each pass to filter both axes with the same row operation.
    for _ in range(2):
        padded = np.pad(values, ((0, 0), (radius, radius)), mode="edge")
        result = np.zeros_like(values)
        for offset, weight in enumerate(kernel):
            result += padded[:, offset:offset + values.shape[1]] * weight
        values = result.T
    return values


def rasterize_selection_path(image_size, path, *, antialias=False):
    """Rasterize one selection or a brush stroke composed of multiple paths."""
    width, height = map(int, image_size)
    if width <= 0 or height <= 0:
        raise ValueError("The source image has no readable dimensions")
    paths = (path,) if isinstance(path, SelectionPath) else path
    entries = []
    padding = 2 if antialias else 0
    for path in paths:
        left, top, right, bottom = path.bounds
        box = (max(left - padding, 0), max(top - padding, 0),
               min(right + padding, width), min(bottom + padding, height))
        if box[2] > box[0] and box[3] > box[1]:
            entries.append((path, box))
    if not entries:
        raise ImageEditWarning("The selection contains no visible image pixels")
    if len(entries) == 1:
        path, bounds = entries[0]
        coverage = _rasterize_path(bounds, path.points)
    else:
        left = min(box[0] for _, box in entries)
        top = min(box[1] for _, box in entries)
        right = max(box[2] for _, box in entries)
        bottom = max(box[3] for _, box in entries)
        bounds = left, top, right, bottom
        coverage = np.zeros((bottom - top, right - left), dtype=bool)
        for path, box in entries:
            x0, y0, x1, y1 = box
            coverage[y0 - top:y1 - top, x0 - left:x1 - left] |= _rasterize_path(box, path.points)
    if not coverage.any():
        raise ImageEditWarning("The selection contains no visible image pixels")
    return SelectionMask(_antialias_mask(coverage) if antialias else coverage, bounds)
