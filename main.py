"""ProEdit Studio entry point."""
from __future__ import annotations

import logging
import os
import sys
import traceback

# PyInstaller windowed builds have no console: make sure stray prints never crash.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")


def _setup_logging():
    from proedit.paths import sub_dir
    log_dir = sub_dir("logs")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.FileHandler(log_dir / "proedit.log", encoding="utf-8"), logging.StreamHandler(sys.stderr)])
    return log_dir


def smoke_test(log) -> int:
    """Verify every bundled dependency loads (used to validate the frozen exe in CI)."""
    import numpy as np
    checks = {}

    def check(name, fn):
        try:
            checks[name] = ("ok", fn())
        except Exception as e:      # noqa: BLE001
            checks[name] = ("FAIL", repr(e))

    def ffmpeg():
        from proedit.ffmpeg_util import ffmpeg_exe, encoder_works
        exe = ffmpeg_exe()
        assert exe, "ffmpeg not found"
        assert encoder_works("libx264"), "libx264 test encode failed"
        return exe

    def pyav():
        import av
        return av.__version__

    def whisper():
        import ctranslate2
        import faster_whisper
        from importlib.resources import files
        vad = [f.name for f in files("faster_whisper").joinpath("assets").iterdir() if f.name.endswith(".onnx")]
        assert vad, "silero VAD model missing"
        return f"faster-whisper {faster_whisper.__version__}, ct2 {ctranslate2.__version__}, cuda devices " \
               f"{ctranslate2.get_cuda_device_count()}"

    def onnx():
        import onnxruntime as ort
        return f"{ort.__version__} {ort.get_available_providers()}"

    def opencv():
        import cv2
        c = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        assert not c.empty(), "haar cascade missing"
        return cv2.__version__

    def render():
        from proedit.core.model import Project, Sequence
        from proedit.render.compositor import Compositor
        proj = Project()
        seq = Sequence.create("smoke")
        proj.sequences.append(seq)
        seq.captions["segments"] = [{"start": 0, "end": 1, "text": "Smoke test", "words": [], "speaker": ""}]
        out = Compositor(proj).render(seq, 0.5, 640, 360)
        assert out.shape == (360, 640, 3) and int(np.asarray(out).max()) > 0
        return "compositor + captions ok"

    def multimedia():
        from PySide6.QtMultimedia import QAudioFormat, QMediaDevices  # noqa: F401
        from PySide6.QtSvg import QSvgRenderer  # noqa: F401
        return "QtMultimedia + QtSvg"

    for name, fn in (("ffmpeg", ffmpeg), ("pyav", pyav), ("whisper", whisper), ("onnxruntime", onnx),
                     ("opencv", opencv), ("qt", multimedia), ("render", render)):
        check(name, fn)
    bad = 0
    for k, (status, info) in checks.items():
        log.info("smoke %-12s %s %s", k, status, info)
        bad += status != "ok"
    return 1 if bad else 0


def main(argv=None):
    argv = argv if argv is not None else sys.argv
    log_dir = _setup_logging()
    log = logging.getLogger("proedit")

    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtGui import QIcon, QPixmap, QPainter, QColor, QFont, QLinearGradient
    from PySide6.QtWidgets import QApplication, QMessageBox, QSplashScreen
    if "--smoke-test" in argv:
        from PySide6.QtGui import QGuiApplication
        _app = QApplication(argv)
        rc = smoke_test(log)
        log.info("smoke test %s", "PASSED" if rc == 0 else "FAILED")
        return rc

    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(argv)
    app.setApplicationName("ProEdit Studio")
    app.setOrganizationName("ProEdit")
    app.setStyle("Fusion")
    from proedit.ui import theme
    app.setStyleSheet(theme.QSS)
    from proedit.paths import resource_path
    icon = resource_path("resources/icon.png")
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))
    if sys.platform == "win32":
        try:   # own taskbar group/icon instead of python's
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ProEdit.Studio.1")
        except Exception:
            pass

    # splash
    pm = QPixmap(560, 300)
    pm.fill(QColor(theme.BG0))
    p = QPainter(pm)
    g = QLinearGradient(0, 0, 560, 0)
    g.setColorAt(0, QColor(theme.PURPLE))
    g.setColorAt(1, QColor(theme.BLUE))
    p.fillRect(0, 290, 560, 10, g)
    f = QFont("Segoe UI", 30, QFont.Bold)
    p.setFont(f)
    p.setPen(QColor("white"))
    p.drawText(40, 140, "ProEdit Studio")
    p.setFont(QFont("Segoe UI", 11))
    p.setPen(QColor(theme.TEXT_DIM))
    p.drawText(42, 175, "Professional video editing · local AI captions")
    p.end()
    splash = QSplashScreen(pm)
    splash.show()
    app.processEvents()

    def excepthook(exc_type, exc, tb):
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        log.error("Unhandled exception:\n%s", text)
        try:
            QMessageBox.critical(None, "Unexpected error",
                                 f"An error occurred (your work is autosaved):\n\n{exc}\n\nLog: {log_dir}")
        except Exception:
            pass

    sys.excepthook = excepthook

    from proedit.ai import model_manager
    model_manager.register_cuda_libs()      # downloaded cuBLAS/cuDNN for GPU AI (Windows)
    from proedit.settings import Settings
    from proedit import hardware as hwmod
    from proedit.media import decoder
    s = Settings.get()
    first_launch = not s.value("hw_profile")
    splash.showMessage("Detecting hardware…", Qt.AlignBottom | Qt.AlignLeft, QColor("white"))
    app.processEvents()
    if first_launch or "--redetect" in argv or s.value("redetect_hw", False):
        s.set_value("redetect_hw", False)
        hw = hwmod.detect()
        s.set_value("hw_profile", hw.to_dict())
    else:
        hw = hwmod.profile_from_dict(s.value("hw_profile"))
    decoder.FRAME_CACHE.set_budget(s.value("frame_cache_mb", hw.frame_cache_mb))
    decoder.HW_DECODE["enabled"] = bool(s.value("hw_decode", hw.cuda_decode))
    try:
        import cv2
        cv2.setNumThreads(max(1, hw.render_threads))
    except Exception:
        pass

    splash.showMessage("Loading editor…", Qt.AlignBottom | Qt.AlignLeft, QColor("white"))
    app.processEvents()
    from proedit.ui.main_window import MainWindow
    win = MainWindow(hw)
    win.show()
    splash.finish(win)

    if first_launch:
        from proedit.ui.dialogs import HardwareDialog
        QTimer.singleShot(300, lambda: HardwareDialog(hw, win, first_launch=True).exec())
    QTimer.singleShot(600, win.check_recovery)
    # open a project passed on the command line (double-clicked .pep)
    for a in argv[1:]:
        if a.lower().endswith(".pep") and os.path.exists(a):
            QTimer.singleShot(700, lambda a=a: win.open_project(a))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
