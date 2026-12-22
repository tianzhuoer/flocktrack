"""Existing photo ratings are read-only."""
from pathlib import Path
from tempfile import TemporaryDirectory

from rating import read_rating


def test_embedded_rating(tmp_path):
    raw = tmp_path / 'DSC.ARW'
    original = b'RAW <xmp:Rating>3</xmp:Rating> rest'
    raw.write_bytes(original)
    assert read_rating(raw) == 3
    assert raw.read_bytes() == original
    assert not raw.with_suffix('.xmp').exists()


def test_sidecar_rating(tmp_path):
    raw = tmp_path / 'DSC.ARW'
    raw.write_bytes(b'raw')
    side = raw.with_suffix('.xmp')
    assert read_rating(raw) == 0
    assert not side.exists()
    for original, expected in [
        (b'<rdf:Description crs:Exposure2012="0.5"/>', 0),
        (b'<rdf:Description xmp:Rating="0" crs:Keep="yes"/>', 0),
        (b'<xmp:Rating>4</xmp:Rating>', 4),
        (b'<rdf:Description xmp:Rating="2"/>', 2),
    ]:
        side.write_bytes(original)
        assert read_rating(raw) == expected
        assert side.read_bytes() == original


if __name__ == '__main__':
    for test in (test_embedded_rating, test_sidecar_rating):
        with TemporaryDirectory() as directory:
            test(Path(directory))
    print('ok')
