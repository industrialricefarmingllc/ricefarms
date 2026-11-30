import unittest

from lucid_social import images
from lucid_social.service import _fix_x_images


class ImageHelperTests(unittest.TestCase):
    def test_resizer_format_adds_jpg_escape_hatch(self):
        url = "https://example.com/wp-content/uploads/a.jpg?resize=1200,820"
        self.assertEqual(images.resizer_format(url), url + "&format=jpg")

    def test_resizer_format_leaves_plain_urls_alone(self):
        url = "https://example.com/wp-content/uploads/a.jpg"
        self.assertEqual(images.resizer_format(url), url)

    def test_resizer_format_keeps_an_explicit_format(self):
        url = "https://example.com/a.jpg?resize=10,10&format=png"
        self.assertEqual(images.resizer_format(url), url)

    def test_resizer_format_ignores_non_image_paths(self):
        url = "https://example.com/page?resize=10,10"
        self.assertEqual(images.resizer_format(url), url)

    def test_webp_signature(self):
        data = b"RIFF" + b"\x00" * 4 + b"WEBP" + b"\x00" * 8
        self.assertTrue(images._is_webp(data))
        self.assertFalse(images._is_webp(b"\xff\xd8\xff\xe0"))
        self.assertFalse(images._is_webp(b"GIF89a"))

    def test_x_webp_rendition_is_rewritten_to_jpeg(self):
        media = [{"url": "https://pbs.twimg.com/media/ABC?format=webp&name=large"}]
        _fix_x_images(media)
        self.assertEqual(media[0]["url"], "https://pbs.twimg.com/media/ABC?format=jpg&name=large")


if __name__ == "__main__":
    unittest.main()
