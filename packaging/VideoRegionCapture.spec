# -*- mode: python ; coding: utf-8 -*-
# Windows exe 빌드 설정:  pyinstaller --noconfirm --clean packaging/VideoRegionCapture.spec
# 결과물: dist/VideoRegionCapture/VideoRegionCapture.exe (+ _internal 폴더)

import os
import sys

from PyInstaller.utils.hooks import collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))
ICON = os.path.join(ROOT, "assets", "icon.ico")
VERSION = os.path.join(SPECPATH, "version_info.txt")

a = Analysis(
    [os.path.join(ROOT, "main.py")],
    pathex=[ROOT],
    binaries=[],
    datas=[],
    hiddenimports=collect_submodules("videocapture"),
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "pytest", "PyInstaller"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="VideoRegionCapture",
    console=False,  # 검은 콘솔 창 없이 실행
    icon=ICON if sys.platform == "win32" else None,
    version=VERSION if sys.platform == "win32" else None,
    upx=False,  # UPX 압축은 백신 오탐을 늘리므로 사용하지 않는다.
    debug=False,
    strip=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="VideoRegionCapture",
)
