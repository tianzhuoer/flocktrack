"""Read-only local RAW source and on-demand JPEG rendering."""
from datetime import datetime
from functools import lru_cache
from io import BytesIO
from pathlib import Path

import exifread
import rawpy
from PIL import Image

RAW_TYPES = {'.arw', '.cr2', '.cr3'}


def capture_time(path):
    with path.open('rb') as stream:
        tags = exifread.process_file(stream, details=False)
    date = str(tags.get('EXIF DateTimeOriginal', ''))
    sub = str(tags.get('EXIF SubSecTimeOriginal', '')).strip()
    try:
        stamp = datetime.strptime(date, '%Y:%m:%d %H:%M:%S')
    except ValueError:
        return None
    return stamp.replace(microsecond=int(sub[:6].ljust(6, '0'))) if sub.isascii() and sub.isdigit() else stamp


@lru_cache(maxsize=2)
def _render(path, size, modified):
    with rawpy.imread(str(path)) as raw:
        try:
            thumb = raw.extract_thumb()
            if thumb.format == rawpy.ThumbFormat.JPEG:
                with Image.open(BytesIO(thumb.data)) as image:
                    dims = sorted(image.size)
                sensor = sorted((raw.sizes.width, raw.sizes.height))
                if all(d >= .95*s for d,s in zip(dims,sensor)) and raw.sizes.flip == 0:
                    return thumb.data
        except (rawpy.LibRawNoThumbnailError, rawpy.LibRawUnsupportedThumbnailError):
            pass
        pixels = raw.postprocess(use_camera_wb=True, output_bps=8)
    output = BytesIO()
    Image.fromarray(pixels).save(output, format='JPEG', quality=95)
    return output.getvalue()


def render(path):
    stat = path.stat()
    return _render(path, stat.st_size, stat.st_mtime_ns)
