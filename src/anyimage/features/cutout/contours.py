"""Extract, smooth, and validate Cutout boundary contours."""

import math

import numpy as np


def _choose_boundary_edge(start, direction, candidates):
    if len(candidates) == 1:
        return candidates[0]
    dx, dy = direction
    turns = [(-dy, dx), direction, (dy, -dx), (-dx, -dy)]
    return min(candidates, key=lambda p: turns.index((p[0] - start[0], p[1] - start[1])))


def _trace_selection_contours(mask):
    mask = np.asarray(mask, dtype=bool)
    if mask.ndim != 2:
        raise ValueError("Cutout Alpha must be two-dimensional")
    edges = {}

    # Walk exposed pixel edges clockwise, keeping the selected pixel on the right.
    padded = np.pad(mask, 1)
    for neighbor, (x0, y0), (x1, y1) in (
        (padded[:-2, 1:-1], (0, 0), (1, 0)),
        (padded[1:-1, 2:], (1, 0), (1, 1)),
        (padded[2:, 1:-1], (1, 1), (0, 1)),
        (padded[1:-1, :-2], (0, 1), (0, 0)),
    ):
        for y, x in np.argwhere(mask & ~neighbor).tolist():
            edges.setdefault((x + x0, y + y0), []).append((x + x1, y + y1))
    if not edges:
        raise ValueError("The Cutout selection has no usable boundary")

    contours = []
    while edges:
        start = min(edges, key=lambda point: (point[1], point[0]))
        current = start
        direction = (1, 0)
        contour = []
        while True:
            candidates = edges.get(current)
            if not candidates:
                raise ValueError("The Cutout boundary is open")
            following = _choose_boundary_edge(current, direction, candidates)
            candidates.remove(following)
            if not candidates:
                del edges[current]
            step = (following[0] - current[0], following[1] - current[1])
            if step != direction or current == start:
                contour.append(current)
            direction = step
            current = following
            if current == start:
                break
        if len(contour) >= 3:
            contours.append(contour)
    if not contours:
        raise ValueError("The Cutout selection is too small")
    return contours


def extract_selection_contours(mask):
    """Group pixel-boundary rings of a binary mask by their enclosing outline."""
    components = []
    outer_areas = []
    holes = []
    for contour in _trace_selection_contours(mask):
        area = contour_area(contour)
        if area > 0:
            components.append([contour])
            outer_areas.append(area)
        elif area < 0:
            holes.append(contour)
    if not components:
        raise ValueError("The Cutout selection has no outer boundary")
    for hole in holes:
        start, end = np.asarray(hole[:2])
        dx, dy = end - start
        sample = (start + end) * 0.5 + np.array([-dy, dx]) * (0.25 / np.hypot(dx, dy))
        owners = [
            index
            for index, component in enumerate(components)
            if points_inside_contours([sample], component[:1])[0]
        ]
        if not owners:
            raise ValueError("The Cutout hole has no enclosing selection component")
        owner = min(owners, key=outer_areas.__getitem__)
        components[owner].append(hole)
    return components


def contour_area(points):
    points = np.asarray(points, dtype=np.float64)
    following = np.roll(points, -1, axis=0)
    return 0.5 * float(
        np.sum(points[:, 0] * following[:, 1] - following[:, 0] * points[:, 1])
    )


def resample_closed_contour(contour, spacing):
    points = np.asarray(contour, dtype=np.float64)
    if len(points) < 3:
        raise ValueError("The lasso does not define a valid image selection")
    segments = np.roll(points, -1, axis=0) - points
    lengths = np.linalg.norm(segments, axis=1)
    points = points[lengths > 1e-8]
    if len(points) < 3:
        raise ValueError("The selection is too small to create a Cutout")
    segments = np.roll(points, -1, axis=0) - points
    lengths = np.linalg.norm(segments, axis=1)
    perimeter = float(lengths.sum())
    if perimeter <= spacing * 3.0:
        raise ValueError("The selection is too small to create a Cutout")
    count = max(3, int(round(perimeter / spacing)))
    distances = np.arange(count, dtype=np.float64) * perimeter / count
    cumulative = np.concatenate(([0.0], np.cumsum(lengths)))
    indices = np.searchsorted(cumulative[1:], distances, side="right")
    factors = (distances - cumulative[indices]) / lengths[indices]
    return points[indices] + segments[indices] * factors[:, None]


def smooth_selection_contour(contour, spacing, iterations=16):
    contour = resample_closed_contour(contour, spacing * 0.25)
    original_area = abs(contour_area(contour))
    for _index in range(iterations):
        contour = (
            np.roll(contour, 1, axis=0) * 0.125
            + contour * 0.75
            + np.roll(contour, -1, axis=0) * 0.125
        )
    smooth_area = abs(contour_area(contour))
    if original_area > 0.0 and smooth_area > 0.0:
        center = contour.mean(axis=0)
        contour = center + (contour - center) * math.sqrt(original_area / smooth_area)
    contour = resample_closed_contour(contour, spacing)
    if contour_area(contour) < 0.0:
        contour = contour[::-1].copy()
    return contour


def points_inside_contours(points, contours):
    """Count ray crossings in small horizontal bands to limit working memory."""
    points = np.asarray(points, dtype=np.float64)
    inside = np.zeros(len(points), dtype=bool)
    if not len(points) or not contours:
        return inside
    starts = np.concatenate(contours, dtype=np.float64)
    ends = np.concatenate([np.roll(c, -1, axis=0) for c in contours], dtype=np.float64)
    lower = np.minimum(starts[:, 1], ends[:, 1])
    upper = np.maximum(starts[:, 1], ends[:, 1])
    usable = upper - lower > 1e-12
    order = np.argsort(points[:, 1])
    for first in range(0, len(points), 64):
        indices = order[first:first + 64]
        x, y = points[indices].T
        active = usable & (lower <= y[-1]) & (upper > y[0])
        ax, ay = starts[active].T
        bx, by = ends[active].T
        crosses = (ay > y[:, None]) != (by > y[:, None])
        crossing_x = ax + (y[:, None] - ay) * (bx - ax) / (by - ay)
        inside[indices] = np.count_nonzero(crosses & (x[:, None] < crossing_x), axis=1) % 2
    return inside


def contour_edge_indices(contours):
    """Index the closed edges of each ring in their concatenated vertex array."""
    edges = []
    offset = 0
    for contour in contours:
        count = len(contour)
        edges.extend((offset + i, offset + (i + 1) % count) for i in range(count))
        offset += count
    return edges


def contour_interior_point(contours, spacing):
    """Choose an interior seed from the largest auxiliary triangle."""
    from mathutils import Vector
    from mathutils.geometry import delaunay_2d_cdt

    input_points = np.concatenate(contours, axis=0)
    result = delaunay_2d_cdt(
        [Vector(point) for point in input_points],
        contour_edge_indices(contours),
        [],
        0,
        max(spacing * 1e-6, 1e-9),
        False,
    )
    planar_points = np.asarray(result[0], dtype=np.float64)
    faces = np.asarray([face for face in result[2] if len(face) == 3], dtype=np.int32)
    triangles = planar_points[faces.reshape(-1, 3)]
    centers = triangles.mean(axis=1)
    inside = np.flatnonzero(points_inside_contours(centers, contours))
    if not len(inside):
        raise ValueError("Unable to triangulate the Cutout selection components")
    triangles = triangles[inside]
    first = triangles[:, 1] - triangles[:, 0]
    second = triangles[:, 2] - triangles[:, 0]
    areas = abs(first[:, 0] * second[:, 1] - first[:, 1] * second[:, 0])
    return centers[inside[np.argmax(areas)]]


def contour_vertex_index(points):
    """Return Blender's float32 search tree and a margin for float64 predicates."""
    from mathutils.kdtree import KDTree

    tree = KDTree(len(points))
    for i, (x, y) in enumerate(points.tolist()):
        tree.insert((x, y, 0), i)
    tree.balance()
    margin = 4 * np.finfo(np.float32).eps * np.abs(points).max()
    return tree, margin


def coincident_pairs(points, index=None):
    """Find contour contacts, checking candidates at original precision."""
    tree, margin = index or contour_vertex_index(points)
    coords = points.tolist()
    for i, (x, y) in enumerate(coords):
        for _, j, _ in tree.find_range((x, y, 0), 1e-8 + margin):
            if j > i and math.dist(coords[i], coords[j]) <= 1e-8:
                yield i, j


def separate_contour_contacts(contours):
    """Open pixel-corner contacts with a subpixel bevel in each incident ring."""
    points = np.concatenate(contours)
    contacts = {i for pair in coincident_pairs(points) for i in pair}
    if not contacts:
        return contours
    result = []
    offset = 0
    for contour in contours:
        ring = contour.copy()
        for i in range(len(ring)):
            if offset + i in contacts:
                before = contour[i-1] - contour[i]
                after = contour[(i+1) % len(ring)] - contour[i]
                length = min(np.linalg.norm(before), np.linalg.norm(after))
                direction = (
                    before / np.linalg.norm(before) + after / np.linalg.norm(after)
                )
                ring[i] += direction * length * 0.125
        result.append(ring)
        offset += len(ring)
    return result


def valid_contours(contours):
    """Reject crossing rings and holes moved outside the outer ring."""
    starts = np.concatenate(contours)
    if any(coincident_pairs(starts)):
        return False
    ends = np.concatenate([np.roll(c, -1, axis=0) for c in contours])
    delta = ends - starts
    count = len(starts)
    following = np.asarray(contour_edge_indices(contours))[:, 1]
    for first in range(0, count, 32):
        ids = np.arange(first, min(first + 32, count))[:, None]
        other = np.arange(count)[None, :]
        a = starts[first : first + 32, None]
        v = delta[first : first + 32, None]
        w = delta[None]
        d = starts[None] - a
        determinant = v[..., 0] * w[..., 1] - v[..., 1] * w[..., 0]
        divisor = np.where(np.abs(determinant) > 1e-12, determinant, 1.0)
        t = (d[..., 0] * w[..., 1] - d[..., 1] * w[..., 0]) / divisor
        u = (d[..., 0] * v[..., 1] - d[..., 1] * v[..., 0]) / divisor
        adjacent = (other == following[ids]) | (ids == following[other])
        if np.any(
            (other > ids)
            & ~adjacent
            & (np.abs(determinant) > 1e-12)
            & (t >= -1e-9)
            & (t <= 1 + 1e-9)
            & (u >= -1e-9)
            & (u <= 1 + 1e-9)
        ):
            return False
    return all(
        points_inside_contours(hole[:1], contours[:1])[0] for hole in contours[1:]
    )


# approximate_polygon: scikit-image 0.25.2, copyright 2009-2022 the scikit-image team.
# BSD-3-Clause; see ../../licenses/scikit-image.txt.
def approximate_polygon(coords, tolerance):
    """Simplify a polygonal chain with the Douglas-Peucker algorithm."""
    if tolerance <= 0:
        return coords
    keep = np.zeros(len(coords), dtype=bool)
    keep[[0, -1]] = True
    stack = [(0, len(coords) - 1)]
    while stack:
        start, end = stack.pop()
        points = coords[start + 1:end]
        if not len(points):
            continue
        a, b = coords[start], coords[end]
        delta = b - a
        from_start, from_end = points - a, points - b
        interior = ((from_start @ delta) > 0) & ((from_end @ delta) < 0)
        distances = np.minimum(np.linalg.norm(from_start, axis=1), np.linalg.norm(from_end, axis=1))
        # Retain the original normal and tie-breaking order for pixel-aligned contours.
        angle = -np.arctan2(*delta)
        normal = np.array([np.cos(angle), np.sin(angle)])
        distances[interior] = abs(np.sum(points[interior] * normal, axis=1) - np.sum(a * normal))
        farthest = np.argmax(distances)
        if distances[farthest] > tolerance:
            split = start + farthest + 1
            keep[split] = True
            stack.extend(((split, end), (start, split)))
    return coords[keep]


def _smooth_pixel_steps(points, sigma):
    """Apply a symmetric Gaussian around a closed pixel ring."""
    radius = int(4 * sigma + 0.5)
    offsets = np.arange(-radius, radius + 1)
    weights = np.exp(-0.5 / sigma**2 * offsets**2)
    weights /= weights.sum()
    smoothed = points * weights[radius]
    for i in range(radius, 0, -1):
        smoothed += (np.roll(points, i, axis=0) + np.roll(points, -i, axis=0)) * weights[radius - i]
    return smoothed


def contours_for_component(component, spacing, strength=1.0, *, pixel_transform=None):
    """Soften pixel steps before simplifying in the target edge-length metric."""
    result = []
    transform = np.eye(2) if pixel_transform is None else pixel_transform
    inverse = np.linalg.inv(transform)
    tolerance = spacing * 0.078125
    for contour in component:
        original = np.asarray(contour, dtype=float)
        if strength > 0:
            samples = resample_closed_contour(original @ inverse, 0.5)
            original = _smooth_pixel_steps(samples, 1.6 * strength) @ transform
        for error in (tolerance * strength, tolerance * strength * 0.5, 0):
            simplified = approximate_polygon(np.vstack((original, original[0])), error)[
                :-1
            ]
            if len(simplified) >= 3 and abs(contour_area(simplified)) > 0.05:
                break
        points = []
        for a, b in zip(simplified, np.roll(simplified, -1, axis=0)):
            count = max(1, int(np.ceil(np.linalg.norm(b - a) / spacing)))
            points.extend(a + np.arange(count)[:, None] / count * (b - a))
        result.append(np.asarray(points))
    if not valid_contours(result):
        if strength == 0:
            raise ValueError("Cutout outline is invalid")
        return contours_for_component(
            component, spacing, strength * 0.5 if strength > 0.125 else 0,
            pixel_transform=transform,
        )
    return result
