# -*- mode: python ; coding: utf-8 -*-
# Motor sin ventana para la app Tauri:
#   python -m PyInstaller --noconfirm --distpath dist StreamUploaderEngine.spec
import sys
from PyInstaller.utils.hooks import collect_all

datas, binaries = [], []
hiddenimports = [
    'api',
    'core.config_manager', 'core.service', 'core.worker', 'core.watcher', 'core.queue',
    'core.browser_session', 'core.log_buffer', 'core.naming', 'core.metadata',
    'core.uploaders', 'core.uploaders.base', 'core.uploaders.browser',
    'core.uploaders.dry_run', 'core.uploaders.eporner', 'core.uploaders.web_form',
    'core.uploaders.xvideos', 'core.uploaders.spankbang', 'yaml',
]

# aiohttp y playwright cargan cosas por nombre en tiempo de ejecución:
# sin sus datos y submódulos el motor empaquetado fallaría al subir.
for package in ('aiohttp', 'playwright'):
    tmp = collect_all(package)
    datas += tmp[0]
    binaries += tmp[1]
    hiddenimports += tmp[2]

a = Analysis(['engine.py'], pathex=['.'], binaries=binaries, datas=datas, hiddenimports=hiddenimports,
             excludes=['tkinter', 'PIL'], noarchive=False, optimize=0)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name='StreamUploaderEngine', debug=False,
          bootloader_ignore_signals=False, strip=False, upx=True, runtime_tmpdir=None,
          console=False, disable_windowed_traceback=False,
          icon='app/src-tauri/icons/icon.ico' if sys.platform == 'win32' else None)
