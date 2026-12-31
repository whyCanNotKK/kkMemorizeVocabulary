from pathlib import Path

root = Path(SPECPATH)
a = Analysis(
    [str(root / 'main.py')], pathex=[str(root)], binaries=[],
    datas=[(str(root / 'docs' / '项目设计说明.md'), 'docs'),
           (str(root / 'vocabulary' / 'migrations' / '*.sql'), 'vocabulary/migrations')],
    hiddenimports=['vocabulary.smoke'], hookspath=[], hooksconfig=[], runtime_hooks=[],
    excludes=['PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets', 'PySide6.QtWebEngineQuick',
              'PySide6.QtPdf', 'PySide6.QtPdfWidgets', 'PySide6.QtQml', 'PySide6.QtQuick',
              'tkinter', 'pytest', 'pytestqt'],
    noarchive=False,
)
# QtTextToSpeech's PyInstaller hook collects native speech plugins and the test backend.
a.binaries = [item for item in a.binaries if 'qtexttospeech_mock' not in Path(item[0]).name]
if not any('texttospeech' in Path(item[0]).parts and 'darwin' in Path(item[0]).name
           for item in a.binaries):
    raise RuntimeError("Missing Qt TextToSpeech Darwin plugin in macOS build")
if not {'objc', 'AppKit', 'Foundation'}.issubset(item[0] for item in a.pure):
    raise RuntimeError("Missing PyObjC for macOS speech shortcuts. Install requirements-macos.lock.txt")
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='kkMemorizeVocabulary',
          debug=False, bootloader_ignore_signals=False, strip=False, upx=False, console=False)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='kkMemorizeVocabulary')
app = BUNDLE(coll, name='kkMemorizeVocabulary.app',
             bundle_identifier='com.whycanotkk.kkMemorizeVocabulary',
             info_plist={'CFBundleName': 'kkMemorizeVocabulary',
                         'CFBundleDisplayName': 'kkMemorizeVocabulary',
                         'NSHighResolutionCapable': True})
