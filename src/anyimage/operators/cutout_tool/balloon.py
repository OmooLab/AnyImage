"""Compute Poisson and Teddy height profiles for Cutout meshes."""

import numpy as np
from scipy.sparse import coo_matrix, diags
from scipy.sparse.linalg import cg

from .contours import contour_edge_indices


DEFAULT_INFLATION = 0.45


def distances_to_contour(points, contour):
    points = np.asarray(points, dtype=np.float64)
    contour = np.asarray(contour, dtype=np.float64)
    squared = np.full(len(points), np.inf, dtype=np.float64)
    for start, end in zip(contour, np.roll(contour, -1, axis=0)):
        segment = end - start
        length_squared = float(segment.dot(segment))
        if length_squared <= 1e-16:
            continue
        factor = np.clip(
            (points - start) @ segment / length_squared,
            0.0,
            1.0,
        )
        nearest = start + factor[:, None] * segment
        squared = np.minimum(
            squared,
            np.sum((points - nearest) ** 2, axis=1),
        )
    return np.sqrt(squared)


def chordal_axis(contour, epsilon=1e-9):
    from mathutils import Vector
    from mathutils.geometry import delaunay_2d_cdt

    contour = np.asarray(contour, dtype=np.float64)
    boundary_count = len(contour)
    boundary_edges = contour_edge_indices([contour])
    result = delaunay_2d_cdt(
        [Vector(point) for point in contour],
        boundary_edges,
        [list(range(boundary_count))],
        1,
        epsilon,
    )
    points = np.asarray(result[0], dtype=np.float64)
    boundary = {tuple(sorted(edge)) for edge in boundary_edges}
    node_indices = {}
    nodes = []
    segments = set()

    def edge_node(edge):
        key = tuple(sorted(edge))
        if key not in node_indices:
            node_indices[key] = len(nodes)
            nodes.append((points[edge[0]] + points[edge[1]]) * 0.5)
        return node_indices[key]

    for face in result[2]:
        if len(face) != 3:
            continue
        edges = zip(face, face[1:] + face[:1])
        internal_nodes = [edge_node(edge) for edge in edges if tuple(sorted(edge)) not in boundary]
        if len(internal_nodes) == 2:
            segments.add(tuple(sorted(internal_nodes)))
        elif len(internal_nodes) == 3:
            center_index = len(nodes)
            nodes.append(points[list(face)].mean(axis=0))
            for midpoint_index in internal_nodes:
                segments.add(tuple(sorted((center_index, midpoint_index))))

    if not nodes:
        nodes.append(contour.mean(axis=0))

    nodes = np.asarray(nodes, dtype=np.float64)
    radii = distances_to_contour(nodes, contour)
    active = set(segments)
    while len(active) > 1:
        degree = [0] * len(nodes)
        for start, end in active:
            degree[start] += 1
            degree[end] += 1
        removable = []
        for edge in active:
            start, end = edge
            leaf = start if degree[start] == 1 else end if degree[end] == 1 else None
            if leaf is None:
                continue
            length = float(np.linalg.norm(nodes[start] - nodes[end]))
            if length < max(radii[leaf] * 0.5, epsilon):
                removable.append(edge)
        if not removable:
            break
        active.difference_update(removable)

    if active:
        used = sorted({index for edge in active for index in edge})
        remap = {old: new for new, old in enumerate(used)}
        nodes = nodes[used]
        radii = radii[used]
        active = {tuple(sorted((remap[start], remap[end]))) for start, end in active}
    else:
        widest = int(np.argmax(radii))
        nodes = nodes[[widest]]
        radii = radii[[widest]]

    return nodes, sorted(active), radii


def smooth_interior_heights(heights, planar_faces, boundary_mask, iterations=2, factor=0.3):
    """Blend each interior height with the mean of its interior neighbors."""
    values = np.asarray(heights, dtype=np.float64).copy()
    faces = np.asarray(planar_faces, dtype=int).reshape(-1, 3)
    edges = np.stack((faces, np.roll(faces, -1, axis=1)), axis=-1).reshape(-1, 2)
    edges = edges[~boundary_mask[edges].any(axis=1)]
    adjacency = coo_matrix((np.ones(len(edges)), tuple(edges.T)), shape=(len(values), len(values)))
    adjacency = (adjacency + adjacency.T).astype(bool)
    degree = np.asarray(adjacency.sum(axis=1)).ravel()
    connected = degree > 0
    for _ in range(iterations):
        average = (adjacency @ values)[connected] / degree[connected]
        values[connected] += factor * (average - values[connected])
        values[boundary_mask] = 0
    return values


def teddy_balloon_heights(
    planar_points,
    planar_faces,
    contour,
    boundary_mask,
    inflation,
):
    points = np.asarray(planar_points, dtype=np.float64)
    boundary_mask = np.asarray(boundary_mask, dtype=bool)
    nodes, segments, radii = chordal_axis(contour)
    squared_heights = np.zeros(len(points), dtype=np.float64)

    for start, end in segments:
        axis_start = nodes[start]
        axis_end = nodes[end]
        axis = axis_end - axis_start
        length_squared = float(axis.dot(axis))
        if length_squared <= 1e-16:
            continue
        factors = np.clip(
            (points - axis_start) @ axis / length_squared,
            0.0,
            1.0,
        )
        centers = axis_start + factors[:, None] * axis
        local_radii = radii[start] + factors * (radii[end] - radii[start])
        distance_squared = np.sum((points - centers) ** 2, axis=1)
        squared_heights = np.maximum(
            squared_heights,
            local_radii * local_radii - distance_squared,
        )

    degree = np.bincount(np.asarray(segments, dtype=int).ravel(), minlength=len(nodes))
    for index in np.flatnonzero(degree != 2):
        distance_squared = np.sum((points - nodes[index]) ** 2, axis=1)
        squared_heights = np.maximum(
            squared_heights,
            radii[index] * radii[index] - distance_squared,
        )

    missing = (~boundary_mask) & (squared_heights <= 0.0)
    if np.any(missing):
        fallback = distances_to_contour(points[missing], contour)
        squared_heights[missing] = fallback * fallback
    heights = inflation * np.sqrt(np.maximum(squared_heights, 0.0))
    heights[boundary_mask] = 0.0
    return smooth_interior_heights(
        heights,
        planar_faces,
        boundary_mask,
    )


def cotangent_poisson_field(
    planar_points,
    planar_faces,
    boundary_mask,
    tolerance=1e-8,
):
    points = np.asarray(planar_points, dtype=np.float64)
    faces = np.asarray(planar_faces, dtype=np.int64)
    if faces.size == 0:
        faces = np.empty((0, 3), dtype=np.int64)
    if faces.ndim != 2 or faces.shape[1] != 3:
        raise ValueError("Balloon profile faces must be triangles")
    boundary_mask = np.asarray(boundary_mask, dtype=bool)
    triangles = points[faces]
    a, b, c = triangles.transpose(1, 0, 2)
    cross = np.abs(np.cross(b - a, c - a))
    usable = cross > 1e-14
    faces = faces[usable]
    a, b, c = a[usable], b[usable], c[usable]
    cross = cross[usable]
    loads = np.bincount(
        faces.ravel(),
        weights=np.repeat(cross / 6.0, 3),
        minlength=len(points),
    )
    edges = np.concatenate([faces[:, pair] for pair in ((1, 2), (0, 2), (0, 1))])
    weights = np.concatenate([
        np.sum((q - p) * (r - p), axis=1) / (2 * cross)
        for p, q, r in ((a, b, c), (b, a, c), (c, a, b))
    ])
    interior = np.flatnonzero(~boundary_mask)
    field = np.zeros(len(points), dtype=np.float64)
    if not len(interior):
        return field

    # Sum both incident triangles before clamping negative cotangent weights.
    adjacency = coo_matrix((weights, tuple(edges.T)), shape=(len(points), len(points)))
    adjacency = (adjacency + adjacency.T).tocsr()
    adjacency.data[adjacency.data <= 1e-14] = 0
    diagonal = np.asarray(adjacency.sum(axis=1)).ravel()[interior]
    if np.any(diagonal <= 1e-14):
        raise ValueError("Unable to build a stable Balloon profile")

    # Boundary heights are zero, but their incident weights stay on the diagonal.
    system = diags(diagonal) - adjacency[interior][:, interior]
    solution, status = cg(
        system, loads[interior], M=diags(1 / diagonal), rtol=tolerance, atol=1e-12,
        maxiter=max(64, min(len(interior) * 4, 4000)),
    )
    if status < 0 or not np.isfinite(solution).all():
        raise ValueError("Unable to solve the Balloon profile")
    field[interior] = np.maximum(solution, 0.0)
    return field


def poisson_balloon_profile(points, faces, boundary, inflation=DEFAULT_INFLATION):
    field = cotangent_poisson_field(points, faces, boundary)
    return 2.0 * float(inflation) * np.sqrt(field)


def balloon_profile(algorithm, planar_points, planar_faces, boundary_mask, components, inflation=DEFAULT_INFLATION):
    algorithm = str(algorithm).upper()
    if algorithm == "POISSON":
        return poisson_balloon_profile(planar_points, planar_faces, boundary_mask, inflation)
    if algorithm != "TEDDY":
        raise ValueError(f"Unknown Balloon profile algorithm: {algorithm}")
    result = np.zeros(len(planar_points), dtype=np.float64)
    for start, end, faces, contour in components:
        result[start:end] = teddy_balloon_heights(
            planar_points[start:end], faces, contour, boundary_mask[start:end], inflation,
        )
    return result
