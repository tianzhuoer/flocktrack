#!/bin/bash
set -euo pipefail
raw=${1:?Pass an absolute path to a sample RAW file}
cd "$(dirname "$0")/.."
dmg=dist/FlockTrack-0.1.0-beta-arm64.dmg
testdir=$(mktemp -d "$PWD/build/validate.XXXXXX")
mount="$testdir/volume"
hdiutil attach -readonly -nobrowse -mountpoint "$mount" "$dmg"
cleanup() {
    hdiutil detach "$mount" && build/portable/bin/python -c 'import sys,shutil; shutil.rmtree(sys.argv[1])' "$testdir"
}
trap cleanup EXIT
cmp LICENSE "$mount/LICENSE"
cmp LICENSE "$mount/FlockTrack.app/Contents/Resources/LICENSE"
test "$(readlink "$mount/Applications")" = /Applications
codesign --verify --deep --strict "$mount/FlockTrack.app"
time build/portable/bin/python macos/smoke.py "$mount/FlockTrack.app" "$raw"
ditto "$mount/FlockTrack.app" "$testdir/FlockTrack.app"
build/portable/bin/python macos/check_tools.py "$testdir/FlockTrack.app"
codesign --verify --deep --strict "$testdir/FlockTrack.app"
open -n --env "FLOCK_RUNTIME_DIR=$testdir/runtime" --env "FLOCK_STATE_DIR=$testdir/state" "$testdir/FlockTrack.app"
build/portable/bin/python - "$testdir" <<'PY'
import sys, json, time
from pathlib import Path
from AppKit import NSRunningApplication
root=Path(sys.argv[1])
for i in range(300):
    view=next((root/'runtime').glob('*.view'),None)
    if view: break
    time.sleep(.1)
server=next((root/'runtime').glob('*.server'))
app=NSRunningApplication.runningApplicationWithProcessIdentifier_(json.loads(server.read_text())['pid'])
assert Path(app.bundleURL().path()).resolve()==root/'FlockTrack.app'
import os,socket,urllib.parse
port=urllib.parse.urlsplit(json.loads(server.read_text())['url']).port
pid=app.processIdentifier()
def stopped():
    try: os.kill(pid,0)
    except ProcessLookupError: return True
    return False
assert view, "missing browser heartbeat"
assert app.terminate()
for i in range(100):
    if not server.exists() and stopped(): break
    time.sleep(.1)
assert not server.exists() and stopped()
with socket.socket() as sock:
    assert sock.connect_ex(('127.0.0.1',port)) != 0
print('PASS Finder launch, browser heartbeat and normal quit')
PY
