import unittest
from types import SimpleNamespace
from anyimage.common import image


class ImageDataTest(unittest.TestCase):
    def test_is_animated_image_accepts_movie_and_sequence(self):
        for source in ("MOVIE", "SEQUENCE", "FILE"):
            self.assertEqual(image.is_animated_image(SimpleNamespace(source=source)), source != "FILE")

    def test_image_user_settings_reads_empty_values(self):
        source_object = SimpleNamespace(
            image_user=SimpleNamespace(
                frame_start=4,
                frame_offset=70,
                frame_duration=12,
                use_cyclic=False,
            )
        )

        self.assertEqual(image.image_user_settings(source_object), (4, 70, 12, False))
        source_object.image_user.use_cyclic = True
        self.assertEqual(image.image_user_settings(source_object), (4, 70, 12, True))

    def test_image_empty_bounds_keep_image_aspect_and_empty_offset(self):
        source = SimpleNamespace(
            data=SimpleNamespace(size=(800, 400)),
            empty_display_size=2.0,
            empty_image_offset=(-0.5, -0.5),
        )

        bounds = image.image_empty_bounds(source)

        self.assertEqual(bounds, (-1.0, 1.0, -0.5, 0.5))
