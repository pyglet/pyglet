"""Tests for converting ImageData between pitches (row padding)."""
import io

from pyglet import image
from pyglet.image.codecs.png import PNGImageDecoder, PNGImageEncoder

# Two RGB rows of 3 pixels each, padded out to a 12 byte pitch.
PADDED_ROWS = [
    bytes([1, 2, 3, 4, 5, 6, 7, 8, 9]) + b'\xee' * 3,
    bytes([11, 12, 13, 14, 15, 16, 17, 18, 19]) + b'\xee' * 3,
]
PACKED = bytes([1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 13, 14, 15, 16, 17, 18, 19])


def _padded_rgb_image():
    """A 3x2 RGB image whose rows are padded to a 12 byte pitch."""
    return image.ImageData(3, 2, 'RGB', b''.join(PADDED_ROWS), 12)


def test_get_data_narrows_padded_rows():
    """Dropping the row padding must keep every pixel of every row."""
    assert _padded_rgb_image().get_data('RGB', 9) == PACKED


def test_encode_decode_padded_image():
    """A padded image must survive a PNG encode/decode round trip."""
    picture = _padded_rgb_image()
    stream = io.BytesIO()
    PNGImageEncoder().encode(picture, 'test.png', stream)

    stream.seek(0)
    loaded = PNGImageDecoder().decode('test.png', stream)

    assert loaded.width == picture.width
    assert loaded.height == picture.height
    assert loaded.get_data('RGB', 9) == PACKED
