"""화면(GUI) 동작 테스트: 실제 창을 띄워 드래그·캡처를 흉내 낸다."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PIL import Image
from PySide6.QtCore import QEventLoop, QPoint, QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from conftest import read_number
from videocapture.capture import Region


def wait(ms: int) -> None:
    """이벤트 루프를 돌리며 기다린다. (QTest.qWait는 GIL을 놓지 않아 작업 스레드가 멈춘다)"""
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


@pytest.fixture(scope="module")
def app():
    QSettings.setDefaultFormat(QSettings.IniFormat)
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path, monkeypatch):
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    out = tmp_path / "저장 폴더"
    out.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: str(out)))
    monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: QMessageBox.Ok))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: pytest.fail(f"warning: {a[2:]}")))
    from videocapture.main_window import MainWindow

    w = MainWindow()
    w.resize(1300, 800)
    w.show()
    QTest.qWaitForWindowExposed(w)
    w._startup(None)  # 시작할 때 저장 폴더를 묻는다
    yield w, out
    if w.worker is not None:
        w.worker.cancel()
        w.worker.wait()
        wait(50)
    w.close()


def drag(view, a: QPoint, b: QPoint):
    QTest.mousePress(view, Qt.LeftButton, Qt.NoModifier, a)
    for i in range(1, 6):
        QTest.mouseMove(view, a + (b - a) * (i / 5))
    QTest.mouseRelease(view, Qt.LeftButton, Qt.NoModifier, b)


def widget_point(view, x, y) -> QPoint:
    """원본 픽셀 좌표 -> 위젯 좌표."""
    dr = view._display_rect()
    s = dr.width() / view.image_size()[0]
    return QPoint(round(dr.left() + x * s), round(dr.top() + y * s))


def test_startup_asks_save_folder(window):
    w, out = window
    assert w.save_dir == out
    assert w.le_dir.text() == str(out)


def test_drag_select_and_manual_capture(window, numbered_video):
    w, out = window
    assert w.open_video(numbered_video)
    view = w.view
    drag(view, widget_point(view, 40, 30), widget_point(view, 200, 150))
    region = view.selection()
    assert region is not None
    assert abs(region.x - 40) <= 2 and abs(region.y - 30) <= 2
    assert abs(region.w - 160) <= 3 and abs(region.h - 120) <= 3
    assert (w.spin_w.value(), w.spin_h.value()) == (region.w, region.h)

    # 영역 안쪽을 끌면 이동
    drag(view, widget_point(view, 100, 80), widget_point(view, 120, 90))
    moved = view.selection()
    assert (moved.w, moved.h) == (region.w, region.h)
    assert abs(moved.x - region.x - 20) <= 2 and abs(moved.y - region.y - 10) <= 2

    # 오른쪽 아래 모서리를 끌면 크기 조절
    br = widget_point(view, moved.x + moved.w, moved.y + moved.h)
    drag(view, br, widget_point(view, 300, 220))
    resized = view.selection()
    assert (resized.x, resized.y) == (moved.x, moved.y)
    assert abs(resized.x + resized.w - 300) <= 2

    # 정확한 값은 숫자 칸으로 지정
    w.spin_x.setValue(10)
    w.spin_y.setValue(20)
    w.spin_w.setValue(100)
    w.spin_h.setValue(50)
    assert view.selection() == Region(10, 20, 100, 50)

    w.seek(50 / 25)
    QTest.keyClick(view, Qt.Key_Return)  # Enter = 캡처
    files = list(out.glob("*.png"))
    assert len(files) == 1
    img = Image.open(files[0])
    assert img.size == (100, 50)
    assert files[0].name == "테스트 영상_00-00-02-000.png"
    assert w.list_saved.count() == 1


def test_navigation_keys(window, numbered_video):
    w, _ = window
    w.open_video(numbered_video)
    w.view.setFocus()
    QTest.keyClick(w, Qt.Key_Period)
    QTest.keyClick(w, Qt.Key_Period)
    assert read_number(w.current.rgb()) == 2
    QTest.keyClick(w, Qt.Key_Comma)
    assert read_number(w.current.rgb()) == 1
    QTest.keyClick(w, Qt.Key_Right)  # +5초
    assert read_number(w.current.rgb()) == 126
    QTest.keyClick(w, Qt.Key_Left)
    assert read_number(w.current.rgb()) == 1


def test_right_click_clears_selection(window, numbered_video):
    w, _ = window
    w.open_video(numbered_video)
    drag(w.view, widget_point(w.view, 10, 10), widget_point(w.view, 100, 100))
    assert w.view.selection() is not None
    QTest.mouseClick(w.view, Qt.RightButton, Qt.NoModifier, widget_point(w.view, 50, 50))
    assert w.view.selection() is None
    assert w.lbl_region.text().startswith("전체 화면")


@pytest.mark.parametrize("mode", ["interval", "change"])
def test_auto_capture_runs_in_background(window, numbered_video, mode):
    w, out = window
    w.open_video(numbered_video)
    w.view.set_selection(Region(0, 0, 160, 120), emit=True)
    w.spin_interval.setValue(1.0)
    w.te_start.set_seconds(0)
    w.te_end.set_seconds(4)
    w.start_auto(mode)
    assert w.worker is not None
    assert not w.btn_start_interval.isEnabled()
    for _ in range(200):
        wait(25)
        if w.worker is None:
            break
    assert w.worker is None
    files = list(out.glob("*.png"))
    if mode == "interval":
        assert len(files) == 5
    else:
        assert len(files) == 1  # 영역(왼쪽 위 빨간 부분)은 변하지 않으므로 첫 장면만 저장
    assert all(Image.open(f).size == (160, 120) for f in files)
    assert w.btn_start_interval.isEnabled()
