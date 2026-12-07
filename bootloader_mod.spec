# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for building standalone native desktop BootloaderMod.

Automatically bundles open-source tools placed under tools/linux/ (on Linux)
or tools/windows/ (on Windows) directly into the single executable.
"""

from pathlib import Path
import sys

os_tag = "windows" if sys.platform == "win32" else "linux"
datas = [("app/static", "app/static")]

# Bundle open-source tools (Platform-Tools + qualcomm/qdl) if present in tools/<os>/
os_tools_dir = Path("tools") / os_tag
if os_tools_dir.is_dir():
    for sub in ("platform-tools", "qdl"):
        sub_dir = os_tools_dir / sub
        if sub_dir.is_dir():
            datas.append((str(sub_dir), f"tools/{os_tag}/{sub}"))

a = Analysis(
    ["run_app.py"],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebEngineQuick",
        "PySide6.Qt3DCore",
        "PySide6.Qt3DRender",
        "PySide6.QtMultimedia",
        "PySide6.QtMultimediaWidgets",
        "PySide6.QtQuick",
        "PySide6.QtQuickWidgets",
        "PySide6.QtQml",
        "PySide6.QtSql",
        "PySide6.QtCharts",
        "PySide6.QtDesigner",
        "PySide6.QtHelp",
        "PySide6.QtNetwork",
        "PySide6.QtOpenGL",
        "PySide6.QtOpenGLWidgets",
        "PySide6.QtPdf",
        "PySide6.QtPositioning",
        "PySide6.QtPrintSupport",
        "PySide6.QtSensors",
        "PySide6.QtSerialPort",
        "PySide6.QtSvg",
        "PySide6.QtTest",
        "PySide6.QtWebChannel",
        "PySide6.QtWebSockets",
        "PySide6.QtXml",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="BootloaderMod",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=(sys.platform != "win32"),
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
