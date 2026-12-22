"""Read existing XMP or embedded ratings without modifying photos."""
import re
from pathlib import Path

_ELEMENT = re.compile(r'(<xmp:Rating>\s*)(\d)(\s*</xmp:Rating>)')
_ATTRIBUTE = re.compile(r'(xmp:Rating\s*=\s*["\'])(\d)')
def _value(text):
    found = _ELEMENT.search(text) or _ATTRIBUTE.search(text)
    if not found:
        return 0
    value = int(found.group(2))
    return value if 0 <= value <= 5 else 0


def read_rating(path):
    path = Path(path)
    side = path.with_suffix('.xmp')
    if side.is_file():
        return _value(side.read_text(encoding='utf-8', errors='replace'))
    with path.open('rb') as stream:
        chunk = stream.read(65536)
    return _value(chunk.decode('utf-8', 'replace'))
