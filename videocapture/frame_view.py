"""영상 미리보기 + 윈도우 캡처 도구처럼 드래그로 영역을 지정하는 위젯."""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QSizePolicy, QWidget

from .capture import Region

ACCENT = QColor(0, 120, 215)
HANDLE_HIT = 7  # 테두리/모서리를 잡을 수 있는 거리(px)
MIN_DRAG = 4  # 이보다 짧게 끌면 클릭으로 본다(px)

_CURSORS = {
    "tl": Qt.SizeFDiagCursor,
    "br": Qt.SizeFDiagCursor,
    "tr": Qt.SizeBDiagCursor,
    "bl": Qt.SizeBDiagCursor,
    "l": Qt.SizeHorCursor,
    "r": Qt.SizeHorCursor,
    "t": Qt.SizeVerCursor,
    "b": Qt.SizeVerCursor,
    "move": Qt.SizeAllCursor,
}


class FrameView(QWidget):
    """현재 프레임을 보여 주고, 마우스 드래그로 캡처 영역을 지정한다.

    - 빈 곳을 드래그: 새 영역
    - 영역 안을 드래그: 이동
    - 테두리/모서리를 드래그: 크기 조절
    - 오른쪽 클릭: 영역 해제(전체 화면)
    영역 좌표는 항상 원본 영상 픽셀 기준이다.
    """

    selectionChanged = Signal(object)  # Region | None

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.ClickFocus)
        self.setMinimumSize(480, 270)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._array: np.ndarray | None = None
        self._image: QImage | None = None
        self._pixmap: QPixmap | None = None
        self._pixmap_key = None
        self._sel: QRectF | None = None  # 원본 픽셀 좌표
        self._drag: dict | None = None
        self._flash = False
        self.placeholder = "‘동영상 열기’ 버튼을 누르거나\n동영상 파일을 이 곳에 끌어다 놓으세요."

    # ------------------------------------------------------------------ 데이터
    def set_frame(self, array: np.ndarray) -> None:
        h, w = array.shape[:2]
        old = self.image_size()
        self._array = array  # QImage가 이 메모리를 그대로 쓰므로 참조를 유지한다.
        self._image = QImage(array.data, w, h, array.strides[0], QImage.Format_RGB888)
        self._pixmap = None
        if old is not None and old != (w, h) and self._sel is not None:
            self._sel = None
            self.selectionChanged.emit(None)
        self.update()

    def clear_frame(self) -> None:
        self._array = self._image = self._pixmap = None
        self.update()

    def image_size(self) -> tuple[int, int] | None:
        return (self._image.width(), self._image.height()) if self._image is not None else None

    def selection(self) -> Region | None:
        if self._sel is None or self._image is None:
            return None
        r = self._sel
        region = Region(round(r.left()), round(r.top()), round(r.width()), round(r.height()))
        return region.clamped(self._image.width(), self._image.height())

    def set_selection(self, region: Region | None, emit: bool = False) -> None:
        size = self.image_size()
        if region is not None and size is not None:
            region = region.clamped(*size)
        self._sel = None if region is None else QRectF(region.x, region.y, region.w, region.h)
        self.update()
        if emit:
            self.selectionChanged.emit(self.selection())

    def flash(self) -> None:
        """캡처했다는 표시로 영역을 잠깐 밝게 깜빡인다."""
        self._flash = True
        self.update()
        QTimer.singleShot(120, self._end_flash)

    def _end_flash(self) -> None:
        self._flash = False
        self.update()

    # ------------------------------------------------------------------ 좌표 변환
    def _display_rect(self) -> QRectF:
        iw, ih = self._image.width(), self._image.height()
        ww, wh = self.width(), self.height()
        scale = min(ww / iw, wh / ih)
        dw, dh = iw * scale, ih * scale
        return QRectF((ww - dw) / 2, (wh - dh) / 2, dw, dh)

    def _to_image(self, pos: QPointF, clamp: bool = True) -> QPointF:
        dr = self._display_rect()
        s = self._image.width() / dr.width()
        x = (pos.x() - dr.left()) * s
        y = (pos.y() - dr.top()) * s
        if clamp:
            x = min(max(0.0, x), self._image.width())
            y = min(max(0.0, y), self._image.height())
        return QPointF(x, y)

    def _to_widget(self, r: QRectF) -> QRectF:
        dr = self._display_rect()
        s = dr.width() / self._image.width()
        return QRectF(dr.left() + r.left() * s, dr.top() + r.top() * s, r.width() * s, r.height() * s)

    def _hit(self, pos: QPointF) -> str | None:
        if self._sel is None:
            return None
        sr = self._to_widget(self._sel)
        x, y, m = pos.x(), pos.y(), HANDLE_HIT
        in_x = sr.left() - m <= x <= sr.right() + m
        in_y = sr.top() - m <= y <= sr.bottom() + m
        if not (in_x and in_y):
            return None
        near_l, near_r = abs(x - sr.left()) <= m, abs(x - sr.right()) <= m
        near_t, near_b = abs(y - sr.top()) <= m, abs(y - sr.bottom()) <= m
        v = "t" if near_t else "b" if near_b else ""
        h = "l" if near_l else "r" if near_r else ""
        if v or h:
            return v + h
        return "move" if sr.contains(pos) else None

    # ------------------------------------------------------------------ 마우스
    def mousePressEvent(self, event):
        if self._image is None:
            return
        pos = event.position()
        if event.button() == Qt.RightButton:
            self.set_selection(None, emit=True)
            return
        if event.button() != Qt.LeftButton:
            return
        hit = self._hit(pos)
        img_pt = self._to_image(pos)
        prev = QRectF(self._sel) if self._sel is not None else None
        if hit == "move":
            self._drag = {"mode": "move", "press": self._to_image(pos, clamp=False), "start": QRectF(self._sel)}
        elif hit:
            s = self._sel
            self._drag = {"mode": "resize", "handle": hit, "edges": [s.left(), s.top(), s.right(), s.bottom()]}
        else:
            self._drag = {"mode": "new", "anchor": img_pt, "press_pos": pos, "prev": prev}
            self._sel = QRectF(img_pt, img_pt)
        self.update()

    def mouseMoveEvent(self, event):
        if self._image is None:
            return
        pos = event.position()
        if self._drag is None:
            hit = self._hit(pos)
            if hit:
                self.setCursor(_CURSORS[hit])
            elif self._display_rect().contains(pos):
                self.setCursor(Qt.CrossCursor)
            else:
                self.unsetCursor()
            return

        iw, ih = self._image.width(), self._image.height()
        d = self._drag
        if d["mode"] == "new":
            p = self._to_image(pos)
            r = QRectF(d["anchor"], p).normalized()
        elif d["mode"] == "move":
            p = self._to_image(pos, clamp=False)
            r = QRectF(d["start"]).translated(p - d["press"])
            dx = -r.left() if r.left() < 0 else (iw - r.right() if r.right() > iw else 0)
            dy = -r.top() if r.top() < 0 else (ih - r.bottom() if r.bottom() > ih else 0)
            r.translate(dx, dy)
        else:
            p = self._to_image(pos)
            left, top, right, bottom = d["edges"]
            handle = d["handle"]
            if "l" in handle:
                left = p.x()
            if "r" in handle:
                right = p.x()
            if "t" in handle:
                top = p.y()
            if "b" in handle:
                bottom = p.y()
            r = QRectF(QPointF(left, top), QPointF(right, bottom)).normalized()
        # 픽셀 단위로 맞춘다.
        self._sel = QRectF(QPointF(round(r.left()), round(r.top())), QPointF(round(r.right()), round(r.bottom())))
        self.update()
        self.selectionChanged.emit(self.selection())

    def mouseReleaseEvent(self, event):
        if self._drag is None or event.button() != Qt.LeftButton:
            return
        d, self._drag = self._drag, None
        if d["mode"] == "new":
            moved = (event.position() - d["press_pos"]).manhattanLength()
            if moved < MIN_DRAG or self.selection() is None:
                self._sel = d["prev"]  # 단순 클릭: 기존 영역 유지
        if self._sel is not None and self.selection() is None:
            self._sel = None
        self.update()
        self.selectionChanged.emit(self.selection())

    # ------------------------------------------------------------------ 그리기
    def _scaled_pixmap(self, dr: QRectF) -> QPixmap:
        dpr = self.devicePixelRatioF()
        tw, th = max(1, round(dr.width() * dpr)), max(1, round(dr.height() * dpr))
        key = (id(self._image), tw, th)
        if self._pixmap is None or self._pixmap_key != key:
            scaled = self._image.scaled(tw, th, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            self._pixmap = QPixmap.fromImage(scaled)
            self._pixmap.setDevicePixelRatio(dpr)
            self._pixmap_key = key
        return self._pixmap

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(32, 32, 32))
        if self._image is None:
            p.setPen(QColor(200, 200, 200))
            f = QFont(self.font())
            f.setPointSizeF(f.pointSizeF() * 1.3)
            p.setFont(f)
            p.drawText(self.rect(), Qt.AlignCenter, self.placeholder)
            return

        dr = self._display_rect()
        p.drawPixmap(dr, self._scaled_pixmap(dr), QRectF(self._pixmap.rect()))
        p.setRenderHint(QPainter.Antialiasing, False)

        if self._sel is None or self._sel.isEmpty():
            self._draw_banner(p, dr, "마우스로 드래그해서 캡처할 영역을 지정하세요  ·  지정하지 않으면 전체 화면을 저장합니다")
            return

        sr = self._to_widget(self._sel)
        shade = QPainterPath()
        shade.setFillRule(Qt.OddEvenFill)
        shade.addRect(dr)
        shade.addRect(sr)
        p.fillPath(shade, QColor(0, 0, 0, 150))
        if self._flash:
            p.fillRect(sr, QColor(255, 255, 255, 160))

        p.setPen(QPen(QColor(255, 255, 255), 1, Qt.SolidLine))
        p.drawRect(sr.adjusted(-1, -1, 0, 0))
        p.setPen(QPen(ACCENT, 2, Qt.DashLine))
        p.drawRect(sr)

        # 모서리·변 가운데 손잡이
        p.setPen(QPen(ACCENT, 1))
        p.setBrush(QColor(255, 255, 255))
        cx, cy = sr.center().x(), sr.center().y()
        for hx, hy in [
            (sr.left(), sr.top()), (cx, sr.top()), (sr.right(), sr.top()),
            (sr.left(), cy), (sr.right(), cy),
            (sr.left(), sr.bottom()), (cx, sr.bottom()), (sr.right(), sr.bottom()),
        ]:
            p.drawRect(QRectF(hx - 4, hy - 4, 8, 8))

        region = self.selection()
        if region is not None:
            text = f"{region.w} × {region.h} px"
            fm = p.fontMetrics()
            tw, th = fm.horizontalAdvance(text) + 12, fm.height() + 6
            ty = sr.top() - th - 4 if sr.top() - th - 4 >= 0 else sr.top() + 6
            label = QRectF(sr.left(), ty, tw, th)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 190))
            p.drawRect(label)
            p.setPen(QColor(255, 255, 255))
            p.drawText(label, Qt.AlignCenter, text)

    def _draw_banner(self, p: QPainter, dr: QRectF, text: str) -> None:
        fm = p.fontMetrics()
        tw, th = fm.horizontalAdvance(text) + 24, fm.height() + 12
        box = QRectF(dr.center().x() - tw / 2, dr.top() + 12, tw, th)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 170))
        p.drawRoundedRect(box, 6, 6)
        p.setPen(QColor(255, 255, 255))
        p.drawText(box, Qt.AlignCenter, text)

    def leaveEvent(self, event):
        if self._drag is None:
            self.unsetCursor()
