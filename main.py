"""동영상 영역 캡처 - 실행 파일.

사용법:  python main.py [동영상 파일]
Windows에서는 run.bat 을 더블클릭하면 됩니다.
"""

from __future__ import annotations

import sys
import traceback
from datetime import datetime
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
LOG_FILE = APP_DIR / "error.log"
APP_NAME = "동영상 영역 캡처"


def _fatal(message: str) -> None:
    """GUI를 띄우기 전에 생긴 오류를 알린다 (콘솔 없이 실행되는 경우 대비)."""
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.user32.MessageBoxW(0, message, APP_NAME, 0x10)
    else:
        print(message, file=sys.stderr)
    sys.exit(1)


try:
    import av  # noqa: F401
    import numpy  # noqa: F401
    import PIL  # noqa: F401
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
    from PySide6.QtWidgets import QApplication, QMessageBox
except ImportError as exc:
    _fatal(f"필요한 구성요소({exc.name})가 설치되어 있지 않습니다.\nrun.bat 을 다시 실행해 주세요.")


def _make_icon() -> QIcon:
    icon = QIcon()
    for size in (16, 32, 48, 64, 256):
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        s = size / 64
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(32, 32, 32))
        p.drawRoundedRect(QRectF(2 * s, 8 * s, 60 * s, 48 * s), 8 * s, 8 * s)
        p.setPen(QPen(QColor(0, 150, 255), max(1.0, 4 * s), Qt.DashLine if size >= 48 else Qt.SolidLine))
        p.setBrush(Qt.NoBrush)
        p.drawRect(QRectF(14 * s, 18 * s, 36 * s, 28 * s))
        p.end()
        icon.addPixmap(pm)
    return icon


def _install_excepthook() -> None:
    def hook(exc_type, exc, tb):
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        try:
            with LOG_FILE.open("a", encoding="utf-8") as f:
                f.write(f"\n===== {datetime.now():%Y-%m-%d %H:%M:%S} =====\n{text}")
        except OSError:
            pass
        if QApplication.instance() is not None:
            QMessageBox.critical(
                None, APP_NAME,
                f"예상하지 못한 오류가 발생했습니다.\n\n{exc_type.__name__}: {exc}\n\n자세한 내용: {LOG_FILE}",
            )

    sys.excepthook = hook


def main() -> int:
    if sys.platform == "win32":
        import ctypes

        try:  # 작업 표시줄에 파이썬 아이콘 대신 프로그램 아이콘이 보이게 한다.
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("VideoRegionCapture")
        except Exception:
            pass

    sys.path.insert(0, str(APP_DIR))
    from videocapture.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(_make_icon())
    _install_excepthook()

    initial = sys.argv[1] if len(sys.argv) > 1 else None
    window = MainWindow(initial_video=initial)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
