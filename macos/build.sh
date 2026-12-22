#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
[[ "$(uname -m)" == arm64 ]] || { echo 'Use an Apple Silicon Mac'; exit 1; }
py=build/portable/bin/python
if [[ ! -x "$py" ]]; then uv venv --managed-python --python 3.12 build/portable; fi
uv pip sync --python "$py" macos/requirements.lock
"$py" macos/icon.py
"$py" -m PyInstaller --clean -y macos/FlockTrack.spec
codesign --verify --deep --strict dist/FlockTrack.app
stage=$(mktemp -d "$PWD/build/image.XXXXXXXX")
trap '"$py" -c "import shutil, sys; shutil.rmtree(sys.argv[1])" "$stage"' EXIT
ditto dist/FlockTrack.app "$stage/FlockTrack.app"
ln -s /Applications "$stage/Applications"
cp LICENSE macos/安装说明.txt "$stage/"
dmg=dist/FlockTrack-0.1.0-beta-arm64.dmg
hdiutil create -ov -fs HFS+ -volname FlockTrack -srcfolder "$stage" -format UDZO "$dmg"
hdiutil verify "$dmg"
