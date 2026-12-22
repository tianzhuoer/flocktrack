"""Check a bundled app with isolated state and one copied RAW file."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen

binary = Path(sys.argv[1]).resolve()/'Contents/MacOS/FlockTrack'
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    photos = root/'测试照片'
    photos.mkdir()
    raw = Path(sys.argv[2])
    shutil.copyfile(raw, photos/raw.name)
    env = dict(HOME=tmp, PATH='/usr/bin:/bin', TMPDIR=tmp,
               FLOCK_RUNTIME_DIR=str(root/'runtime'), FLOCK_STATE_DIR=str(root/'state'))
    proc = subprocess.Popen([binary, '--no-browser', photos], cwd=tmp, env=env)
    try:
        for _ in range(600):
            info = next((root/'runtime').glob('*.server'), None)
            if info:
                break
            if proc.poll() is not None:
                raise RuntimeError(proc.returncode)
            time.sleep(.1)
        assert info, 'server timeout'
        url = json.loads(info.read_text())['url']
        def get(path):
            with urlopen(url+path, timeout=30) as r:
                return r.read()
        assert b'FlockTrack' in get('')
        for item in ['workspace.css','sequence.js','identify.js','live-status.js']:
            assert get('static/'+item)
        assert json.loads(get('frames?metadata=1'))[0]['name']==raw.name
        assert json.loads(get('session'))['folder']==str(photos.resolve())
        for path in ('thumb/0','photo/0'):
            assert get(path).startswith(b'\xff\xd8')
        assert list(photos.iterdir()) == [photos/raw.name]
        print('PASS packaged app, assets, metadata, session, thumbnail and photo')
    finally:
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=10)
