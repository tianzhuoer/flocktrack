from pathlib import Path
root = Path(SPECPATH).parent
a = Analysis([str(root/'macos/desktop.py')], pathex=[str(root)],
             datas=[(str(root/'LICENSE'), '.'),
                    (str(root/'skills/flocktrack-status'), 'skills/flocktrack-status'), (str(root/'static'), 'static'), (str(root/'build/favicon.ico'), 'static')], excludes=['tkinter','pytest'])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='FlockTrack',
          console=False, target_arch='arm64')
coll = COLLECT(exe, a.binaries, a.datas, name='FlockTrack')
app = BUNDLE(coll, name='FlockTrack.app', icon=str(root/'build/FlockTrack.icns'),
             bundle_identifier='app.flocktrack.desktop', version='0.1.0',
             info_plist={'CFBundleVersion':'1','LSMinimumSystemVersion':'15.0',
                         'CFBundleDevelopmentRegion':'zh_CN',
                         'NSHighResolutionCapable':True,
                         'NSPicturesFolderUsageDescription':'读取你选择的观测照片并保存导出截图。'})
