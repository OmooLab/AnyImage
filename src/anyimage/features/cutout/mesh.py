"""Build the Cutout support mesh from its selection mask."""

import numpy as np

from .contours import (
    coincident_pairs,
    contour_area,
    contour_edge_indices,
    contour_interior_point,
    contour_vertex_index,
    contours_for_component,
    extract_selection_contours,
    separate_contour_contacts,
    smooth_selection_contour,
    valid_contours,
)


# Keep predicate tolerances independent of scene units and requested density.
NORMALIZED_EDGE_LENGTH = 32.0


def triangle_edge_keys(faces, vertex_count):
    """Encode undirected edges in order opposite each triangle's three vertices."""
    a, b, c = np.asarray(faces, dtype=np.int64).T
    start = np.concatenate((b, c, a))
    end = np.concatenate((c, a, b))
    return np.minimum(start, end) * vertex_count + np.maximum(start, end)


def face_edge_counts(faces):
    """Return each undirected face edge and its number of incident faces."""
    vertex_count = int(np.max(faces, initial=0)) + 1
    keys, counts = np.unique(triangle_edge_keys(faces, vertex_count), return_counts=True)
    return np.column_stack(divmod(keys, vertex_count)), counts


def _component_roots(size, a, b):
    """Join adjacent runs or vertices, keeping each component's first index."""
    roots = np.arange(size)
    while len(a):
        np.minimum.at(roots, np.maximum(a, b), np.minimum(a, b))
        # Compress parent chains before joining roots still linked by an edge.
        parents = roots[roots]
        while not np.array_equal(roots, parents):
            roots, parents = parents, parents[parents]
        a, b = roots[a], roots[b]
        remaining = a != b
        a, b = a[remaining], b[remaining]
    return roots


def _constraint_vertices(points, a, b, tree, margin):
    """Find the vertices along one constraint in direction from a to b."""
    delta = points[b] - points[a]
    length = np.linalg.norm(delta)
    if length <= 1e-8:
        raise ValueError("Cutout constraint collapsed during normalization")
    center = (points[a] + points[b]) / 2
    nearby = tree.find_range((*center, 0), length / 2 + 1e-8 + margin)
    if len(nearby) == 2:
        return a, b
    candidates = np.array([index for _, index, _ in nearby], dtype=int)
    offset = points[candidates] - points[a]
    fraction = offset @ delta / length**2
    distance = np.linalg.norm(offset - fraction[:, None] * delta, axis=1)
    valid = (fraction >= -1e-10) & (fraction <= 1 + 1e-10) & (distance < 1e-8)
    return candidates[valid][np.argsort(fraction[valid])]


def _normalize_constraints(points, edges):
    """Merge coincident vertices and split constraints at existing vertices."""
    index = contour_vertex_index(points)
    contacts = list(coincident_pairs(points, index))
    if contacts:
        roots = _component_roots(len(points), *np.asarray(contacts).T)
        used, inverse = np.unique(roots, return_inverse=True)
        points, edges = points[used], inverse[np.asarray(edges)]
        index = contour_vertex_index(points)
    segments = []
    seen = {}
    sources = {}
    for marker, (a, b) in enumerate(edges, 1):
        ids = _constraint_vertices(points, a, b, *index)
        for x, y in zip(ids, ids[1:]):
            key = tuple(sorted((int(x), int(y))))
            if key in seen:
                sources[seen[key]].add(marker)
                continue
            identity = len(segments) + 1
            seen[key] = identity
            sources[identity] = {marker}
            segments.append((int(x), int(y), identity))
    return points, segments, sources


def triangulate(contours, spacing):
    """Build and validate a quality mesh with complete constraint chains."""
    from . import tangle

    points = np.concatenate(contours)
    if len(points) > 20000:
        raise ValueError("Cutout constraint vertex limit exceeded")
    edges = contour_edge_indices(contours)
    input_points = points
    points, segments, sources = _normalize_constraints(points, edges)
    points = np.vstack((points, contour_interior_point(contours, spacing)))
    holes = [contour_interior_point([contour], spacing).tolist() for contour in contours[1:]]
    raw_points, raw_faces, raw_segments = tangle.build_mesh(
        points.tolist(), segments, holes, np.sqrt(3) / 4 * spacing**2
    )
    points = np.asarray(raw_points)
    faces = np.asarray(raw_faces, dtype=np.int32).reshape(-1, 3)
    if not len(faces) or not np.isfinite(points).all():
        raise ValueError("Cutout triangulation is empty or nonfinite")
    used = np.unique(faces)
    remap = np.full(len(points), -1, dtype=np.int32)
    remap[used] = np.arange(len(used))
    points, faces = points[used], remap[faces]
    triangles = points[faces]
    a, b, c = triangles.transpose(1, 0, 2)
    areas = abs(np.cross(b - a, c - a)) / 2
    expected_area = abs(contour_area(contours[0])) - sum(
        abs(contour_area(c)) for c in contours[1:]
    )
    if np.any(areas <= 1e-10) or not np.isclose(
        areas.sum(), expected_area, rtol=1e-8, atol=1e-7
    ):
        raise ValueError("Cutout triangulation has degenerate faces or incorrect area")
    face_edges, counts = face_edge_counts(faces)
    if counts.max() > 2:
        raise ValueError("Cutout triangulation has nonmanifold edges")
    roots = _component_roots(len(points), *face_edges.T)
    if (
        np.any(roots != roots[0])
        or 1 - len(points) + len(face_edges) - len(faces) != len(contours) - 1
    ):
        raise ValueError(
            "Cutout triangulation has incorrect component or hole topology"
        )
    actual_edges = {tuple(e) for e in face_edges}
    chains = [[] for _ in edges]
    for a, b, marker in raw_segments:
        if marker in sources and min(remap[a], remap[b]) >= 0:
            edge = tuple(sorted((int(remap[a]), int(remap[b]))))
            if edge in actual_edges:
                for original in sources[marker]:
                    chains[original - 1].append(edge)
    for (a, b), chain in zip(edges, chains):
        error = "Cutout lost a boundary constraint"
        if not chain:
            raise ValueError(error)
        chain = np.asarray(chain)
        start, end = input_points[[a, b]]
        delta = end - start
        length = np.linalg.norm(delta)
        vertices = np.unique(chain)
        distance = np.linalg.norm(
            points[vertices]
            - start
            - ((points[vertices] - start) @ delta / length**2)[:, None] * delta,
            axis=1,
        )
        covered = np.linalg.norm(
            points[chain[:, 1]] - points[chain[:, 0]], axis=1
        ).sum()
        endpoint_distance = np.linalg.norm(points[vertices, None] - [start, end], axis=2)
        endpoints = vertices[endpoint_distance.argmin(axis=0)]
        adjacency = {}
        for x, y in chain:
            adjacency.setdefault(x, set()).add(y)
            adjacency.setdefault(y, set()).add(x)
        visited = set()
        pending = [endpoints[0]]
        while pending:
            vertex = pending.pop()
            if vertex not in visited:
                visited.add(vertex)
                pending.extend(adjacency.get(vertex, ()))
        if (
            distance.max() > 1e-6
            or endpoint_distance.min(axis=0).max() > 1e-6
            or endpoints[1] not in visited
            or not np.isclose(covered, length, rtol=1e-7, atol=1e-6)
        ):
            raise ValueError(error)
    return points, faces


def support_mesh(points, faces, *, max_vertices=50000):
    """Split boundary chords once so every face has an interior height sample."""
    edges, counts = face_edge_counts(faces)
    boundary = np.zeros(len(points), dtype=bool)
    boundary[edges[counts == 1]] = True
    chords = edges[(counts == 2) & boundary[edges].all(axis=1)]
    midpoints = {tuple(edge): len(points) + i for i, edge in enumerate(chords)}
    if len(points) + len(chords) > max_vertices:
        raise ValueError("Cutout support vertex limit exceeded")
    if not len(chords) and not boundary[faces].all(axis=1).any():
        return points, faces, boundary
    vertices = points.tolist() + points[chords].mean(axis=1).tolist()
    output = []
    for face in faces:
        pieces = [list(face)]
        for i in range(3):
            a, b = face[i], face[(i+1) % 3]
            midpoint = midpoints.get(tuple(sorted((a, b))))
            if midpoint is None:
                continue
            # Splitting retains the order of the two remaining outer edges.
            for index, piece in enumerate(pieces):
                if a in piece and b in piece:
                    opposite = next(vertex for vertex in piece if vertex != a and vertex != b)
                    pieces[index:index + 1] = [(a, midpoint, opposite), (midpoint, b, opposite)]
                    break
        if len(pieces) == 1 and boundary[face].all():
            if len(vertices) >= max_vertices:
                raise ValueError("Cutout support vertex limit exceeded")
            midpoint = len(vertices)
            vertices.append(points[face].mean(axis=0).tolist())
            pieces = [(face[i], face[(i+1) % 3], midpoint) for i in range(3)]
        output.extend(pieces)
    # Chord midpoints and face centers are interior vertices.
    boundary = np.pad(boundary, (0, len(vertices) - len(points)))
    return np.asarray(vertices), np.asarray(output, dtype=np.int32), boundary


def _mask_runs(mask):
    """Label horizontal runs, joining only those sharing an edge on adjacent rows."""
    stride = mask.shape[1] + 1
    padded = np.pad(mask, ((0, 0), (1, 1)))
    changes = padded[:, :-1] != padded[:, 1:]
    transitions = np.flatnonzero(changes)
    starts, stops = transitions[::2], transitions[1::2]

    # Each overlap starts at the left endpoint of either run.
    overlap = padded[1:, 1:] & padded[:-1, 1:] & (changes[1:] | changes[:-1])
    links = np.flatnonzero(overlap)
    upper = starts.searchsorted(links, side="right") - 1
    lower = starts.searchsorted(links + stride, side="right") - 1
    groups = _component_roots(len(starts), upper, lower)
    areas = np.bincount(groups, stops - starts, minlength=len(starts))
    return starts, stops, groups, areas


def _toggle_runs(mask, starts, stops):
    """Invert the selected row intervals by flipping at each endpoint."""
    if not len(starts):
        return
    edges = np.zeros((len(mask), mask.shape[1] + 1), dtype=np.uint8)
    edges.flat[starts] = edges.flat[stops] = 1
    np.bitwise_xor.accumulate(edges, axis=1, out=edges)
    mask ^= edges[:, :-1].view(bool)


def prepare_mask(visible, transform, fine_outline):
    """Keep significant islands and fill holes at the target mesh spacing."""
    mask = np.array(visible, dtype=bool)
    starts, stops, groups, areas = _mask_runs(mask)
    if not len(areas):
        return mask
    remove = areas < 16
    remove[np.argmax(areas)] = False
    discard = remove[groups]
    _toggle_runs(mask, starts[discard], stops[discard])

    starts, stops, groups, areas = _mask_runs(~mask)
    height, width = mask.shape
    y, left = divmod(starts, width + 1)
    right = stops % (width + 1)
    border = (left == 0) | (right == width) | (y == 0) | (y == height - 1)
    fill = np.ones(len(areas), dtype=bool)
    fill[groups[border]] = False
    if fine_outline:
        fill &= areas * abs(np.linalg.det(transform)) <= 0.04 * NORMALIZED_EDGE_LENGTH**2
        # The root is the first run in row order, so y[root] is the top.
        x_min, x_max, bottom = left.copy(), right.copy(), y.copy()
        np.minimum.at(x_min, groups, left)
        np.maximum.at(x_max, groups, right)
        np.maximum.at(bottom, groups, y)
        spans = np.column_stack((x_max - x_min, bottom - y + 1)) @ np.abs(transform)
        fill &= spans.max(axis=1) <= 0.25 * NORMALIZED_EDGE_LENGTH
    holes = fill[groups]
    _toggle_runs(mask, starts[holes], stops[holes])
    return mask


def build_mesh(
    visible,
    spacing,
    *,
    pixel_transform=None,
    fine_outline=True,
    include_components=True,
):
    """Return pixel-space quality triangles, component ranges and final Mask."""
    if not np.isfinite(spacing) or spacing <= 0:
        raise ValueError("Cutout point spacing must be greater than zero")
    transform = (
        np.eye(2) if pixel_transform is None else np.asarray(pixel_transform)
    ) * (NORMALIZED_EDGE_LENGTH / spacing)
    inverse = np.linalg.inv(transform)
    mask = prepare_mask(visible, transform, fine_outline)
    if not mask.any():
        raise ValueError("The Cutout selection contains no visible image pixels")
    points, faces, boundaries, components = [], [], [], []
    offset = 0
    for component in extract_selection_contours(mask):
        raw = separate_contour_contacts([np.asarray(c) @ transform for c in component])
        if fine_outline:
            contours = contours_for_component(raw, NORMALIZED_EDGE_LENGTH, pixel_transform=transform)
        else:
            contours = []
            for ring in raw:
                perimeter = np.linalg.norm(np.roll(ring, -1, axis=0) - ring, axis=1).sum()
                smooth = smooth_selection_contour(ring, min(NORMALIZED_EDGE_LENGTH, perimeter / 8))
                contours.append(np.clip(smooth @ inverse, (0, 0), mask.shape[::-1]) @ transform)
            if not valid_contours(contours):
                raise ValueError("Cutout simplified outline is invalid")
        vertices, triangles = triangulate(contours, NORMALIZED_EDGE_LENGTH)
        vertices, triangles, boundary = support_mesh(
            vertices, triangles, max_vertices=50000-offset
        )
        points.append(vertices @ inverse)
        faces.append(triangles + offset)
        boundaries.append(boundary)
        if include_components:
            components.append(
                (offset, offset + len(vertices), triangles, contours[0] @ inverse)
            )
        offset += len(vertices)
    return np.concatenate(points), np.concatenate(faces), np.concatenate(boundaries), components, mask
