"""Run standalone to avoid touching the user's progress or opening a picker."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


def check(root, photos):
    a, b = root/'A', root/'B'
    a.mkdir()
    b.mkdir()
    for n, path in enumerate((a, b)):
        (path/f'{n}.ARW').symlink_to(photos[n])
    os.environ.update(FLOCK_RAW_DIR=str(a), FLOCK_STATE_DIR=str(root/'state'))
    from app import app
    app.testing = True
    client = app.test_client()

    def choose(path):
        with patch('launcher.choose_folder', return_value=path):
            return client.post('/choose-folder', json={}, headers={'Origin':'http://localhost'})

    assert client.post('/choose-folder', json={}).status_code == 403
    assert choose(None).json['cancelled']
    assert choose(root).status_code == 400
    # A stale browser tab must have no rating write endpoint.
    assert '/ratings' not in {rule.rule for rule in app.url_map.iter_rules()}
    session = client.get('/session').json
    session['state'] = {'frame':0, 'note':'A'}
    assert client.put('/session', json=session).status_code == 200
    thumb = client.get('/thumb/0')
    assert thumb.status_code == 200
    key = choose(b).json['workspace']
    query = '?workspace='+key
    assert client.get('/frames'+query).json == ['1.ARW']
    assert client.get('/frames').json == ['0.ARW']
    assert client.get('/session'+query).json['state'] == {}
    assert client.put('/session'+query, json=session).status_code == 409
    other = client.get('/thumb/0'+query)
    assert other.status_code == 200 and thumb.data != other.data
    assert client.get('/crop-preview/0'+query+'&l=0&t=0&r=100&b=100').status_code == 200
    back = choose(a).json['workspace']
    assert client.get('/session?workspace='+back).json['state'] == session['state']
    assert client.get('/frames?workspace=unknown').status_code == 404


if __name__ == '__main__':
    import sys
    if len(sys.argv) != 3:
        sys.exit('Usage: python test_folders.py first.ARW second.ARW')
    with TemporaryDirectory() as temp:
        check(Path(temp), [Path(p).resolve() for p in sys.argv[1:3]])
    print('ok')
