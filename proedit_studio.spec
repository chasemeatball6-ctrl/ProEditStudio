# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for a single-file PROEDIT_STUDIO.exe.

Build (Windows):   build.bat
Manual:            pyinstaller --noconfirm --clean proedit_studio.spec

Bundled: Python, Qt (Widgets/Multimedia/Svg), FFmpeg (ffmpeg.exe with NVENC), PyAV,
OpenCV, NumPy/SciPy, faster-whisper + CTranslate2, ONNX Runtime, Silero VAD.
NOT bundled (downloaded in-app by the Model Manager): Whisper weights, U2-Net weights,
NVIDIA cuBLAS/cuDNN pack.
"""
import os
import sys
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = os.path.abspath(SPECPATH)
ONEFILE = os.environ.get("PROEDIT_ONEDIR") != "1"   # set PROEDIT_ONEDIR=1 for a folder build (faster start)

datas = [
    (os.path.join(ROOT, "resources"), "resources"),
    (os.path.join(ROOT, "docs", "USER_GUIDE.md"), "docs"),
    (os.path.join(ROOT, "LICENSES.txt"), "."),
]
datas += collect_data_files("imageio_ffmpeg", subdir="binaries")    # ffmpeg executable
datas += collect_data_files("faster_whisper")                        # silero_vad onnx
datas += collect_data_files("cv2", includes=["data/*.xml"])          # Haar cascades (auto reframe)

binaries = []
binaries += collect_dynamic_libs("ctranslate2")
binaries += collect_dynamic_libs("onnxruntime")
binaries += collect_dynamic_libs("av")

hiddenimports = [
    "PySide6.QtMultimedia", "PySide6.QtSvg",
    "av", "av.audio", "av.video", "av.codec.hwaccel",
    "faster_whisper", "ctranslate2", "tokenizers",
    "onnxruntime",
    "scipy.signal", "scipy.ndimage",
    "psutil",
]
hiddenimports += collect_submodules("proedit")
hiddenimports += collect_submodules("av")

excludes = [
    "tkinter", "matplotlib", "IPython", "pytest", "PyQt5", "PyQt6",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
    "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.Qt3DExtras", "PySide6.QtQuick3D",
    "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtGraphs", "PySide6.QtLocation",
    "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtDesigner", "PySide6.QtBluetooth",
    "PySide6.QtNfc", "PySide6.QtSensors", "PySide6.QtSerialPort", "PySide6.QtRemoteObjects",
    "PySide6.QtScxml", "PySide6.QtTextToSpeech", "PySide6.QtHttpServer", "PySide6.QtSpatialAudio",
    "torch", "tensorflow",
]

a = Analysis(
    [os.path.join(ROOT, "main.py")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=excludes,
    noarchive=False,
)

# drop big Qt pieces the app never loads (QML / WebEngine resources / translations)
_drop = ("Qt6WebEngine", "QtWebEngineProcess", "qtwebengine_", "Qt6Quick3D", "Qt6Pdf", "Qt6Designer",
         "translations" + os.sep + "qtwebengine")
a.binaries = [b for b in a.binaries if not any(d in b[0] for d in _drop)]
a.datas = [d for d in a.datas if not any(x in d[0] for x in _drop)]

pyz = PYZ(a.pure)
icon = os.path.join(ROOT, "resources", "icon.ico")
version_file = os.path.join(ROOT, "tools", "version_info.txt")

if ONEFILE:
    exe = EXE(
        pyz, a.scripts, a.binaries, a.datas, [],
        name="PROEDIT_STUDIO",
        icon=icon,
        version=version_file if sys.platform == "win32" else None,
        console=False,
        upx=False,                  # UPX corrupts Qt/CUDA DLLs and triggers antivirus
        runtime_tmpdir=None,
        disable_windowed_traceback=False,
    )
else:
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="PROEDIT_STUDIO", icon=icon,
              version=version_file if sys.platform == "win32" else None, console=False, upx=False)
    coll = COLLECT(exe, a.binaries, a.datas, upx=False, name="PROEDIT_STUDIO")
