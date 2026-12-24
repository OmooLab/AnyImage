from unittest.mock import patch
import numpy as np


from anyimage.features.cutout import balloon
from anyimage.features.cutout.balloon import poisson_balloon_profile
from anyimage.features.cutout.mesh import build_mesh


def test_small_quality_mesh_has_positive_balloon_support():
    points, faces, boundary, _, _ = build_mesh(np.ones((2, 2), dtype=bool), 32)
    profile = poisson_balloon_profile(points, faces, boundary)
    assert np.all(profile[boundary] == 0)
    assert profile.max() > 0


FACES = ((0, 1, 4), (1, 2, 4), (2, 3, 4), (3, 0, 4))
BOUNDARY = np.asarray((True, True, True, True, False))


def rectangle(width, height):
    return np.asarray(((0, 0), (width, 0), (width, height), (0, height), (width / 2, height / 2)))


def test_poisson_balloon_profile_scales_in_world_units():
    points = rectangle(2, 2)
    original = poisson_balloon_profile(points, FACES, BOUNDARY)
    scaled = poisson_balloon_profile(points * 2.0, FACES, BOUNDARY)
    assert np.all(original[:4] == 0.0)
    assert np.isclose(original[4], np.sqrt(1 / 3), atol=1e-6)
    assert np.isclose(scaled[4], original[4] * 2.0, atol=1e-6)


def test_poisson_balloon_profile_makes_wide_selections_thicker():
    wide = poisson_balloon_profile(rectangle(4, 2), FACES, BOUNDARY)
    narrow = poisson_balloon_profile(rectangle(4, 0.6), FACES, BOUNDARY)
    assert wide[4] > narrow[4]


def test_poisson_combines_signed_weights_before_clamping_shared_edges():
    points = [(0, 0), (6, 0), (6, 4), (0, 4), (1, 1), (4, 2)]
    faces = [(0, 1, 4), (1, 5, 4), (1, 2, 5), (2, 3, 5), (3, 4, 5), (3, 0, 4)]
    field = balloon.cotangent_poisson_field(points, faces, np.arange(6) < 4)
    # The two interior vertices have a shared edge with weight 5/4.
    np.testing.assert_allclose(field, [0, 0, 0, 0, 59 / 57, 94 / 57], atol=1e-12)


def test_teddy_balloon_profile_uses_chordal_axis_radius():
    points = rectangle(4, 2)
    nodes = np.asarray(((1, 1), (3, 1)), dtype=float)
    with patch.object(balloon, "chordal_axis", return_value=(nodes, [(0, 1)], np.ones(2))):
        profile = balloon.teddy_balloon_heights(points, FACES, points[:4], BOUNDARY)
    assert np.all(profile[:4] == 0.0)
    assert np.isclose(profile[4], 0.5, atol=1e-6)


def test_teddy_profile_smooths_across_interior_edges_only():
    faces = np.array([[0, 1, 2], [1, 2, 3], [3, 2, 4]])
    boundary = np.array([True, False, False, False, True])
    heights = balloon.smooth_interior_heights([0, 1, 3, 5, 0], faces, boundary, iterations=1)
    np.testing.assert_allclose(heights, [0, 1.9, 3, 4.1, 0])
