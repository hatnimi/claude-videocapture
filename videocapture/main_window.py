"""프로그램 메인 화면."""

from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QSettings, QStandardPaths, Qt, QTime, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QSplitter,
    QStyle,
    QStyleOptionSlider,
    QTabWidget,
    QTimeEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import APP_NAME
from .capture import ImageSaver, Region, crop
from .frame_view import FrameView
from .video_reader import VideoOpenError, VideoReader
from .worker import CaptureJob, CaptureWorker

VIDEO_FILTER = (
    "동영상 파일 (*.mp4 *.mkv *.avi *.mov *.wmv *.webm *.flv *.m4v *.ts *.mts *.m2ts "
    "*.mpg *.mpeg *.3gp *.ogv);;모든 파일 (*.*)"
)


def fmt_time(t: float, ms: bool = False) -> str:
    total = max(0, int(round(t * 1000)))
    h, rem = divmod(total, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, milli = divmod(rem, 1000)
    text = f"{h:02d}:{m:02d}:{s:02d}"
    return f"{text}.{milli:03d}" if ms else text


class ClickSlider(QSlider):
    """홈을 클릭하면 그 위치로 바로 이동하는 슬라이더."""

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.maximum() > self.minimum():
            opt = QStyleOptionSlider()
            self.initStyleOption(opt)
            style = self.style()
            handle = style.subControlRect(QStyle.CC_Slider, opt, QStyle.SC_SliderHandle, self)
            if not handle.contains(event.position().toPoint()):
                groove = style.subControlRect(QStyle.CC_Slider, opt, QStyle.SC_SliderGroove, self)
                span = max(1, groove.width() - handle.width())
                x = int(event.position().x() - groove.x() - handle.width() / 2)
                self.setValue(QStyle.sliderValueFromPosition(self.minimum(), self.maximum(), x, span))
        super().mousePressEvent(event)


class TimeEdit(QTimeEdit):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDisplayFormat("HH:mm:ss")
        self.setTimeRange(QTime(0, 0), QTime(23, 59, 59, 999))

    def seconds(self) -> float:
        return QTime(0, 0).msecsTo(self.time()) / 1000.0

    def set_seconds(self, t: float) -> None:
        self.setTime(QTime(0, 0).addMSecs(int(round(max(0.0, t) * 1000))))


class MainWindow(QMainWindow):
    def __init__(self, initial_video: str | None = None, ask_save_dir_on_start: bool = True):
        super().__init__()
        self.settings = QSettings("VideoRegionCapture", "VideoRegionCapture")
        self.reader: VideoReader | None = None
        self.current = None
        self.video_path: Path | None = None
        self.save_dir: Path | None = None
        self.worker: CaptureWorker | None = None
        self._job_saved = 0
        self._pending_seek = 0.0
        self._was_playing = False
        self._play_t0 = 0.0
        self._play_wall0 = 0.0

        self.setWindowTitle(APP_NAME)
        self.setAcceptDrops(True)
        self._build_ui()
        self._build_shortcuts()
        self._load_settings()
        self._set_video_loaded(False)
        self._set_job_running(False)
        if ask_save_dir_on_start:
            QTimer.singleShot(200, lambda: self._startup(initial_video))

    # ================================================================== 화면 구성
    def _build_ui(self) -> None:
        # ---------------- 왼쪽: 미리보기 + 재생 조작
        self.view = FrameView()
        self.view.selectionChanged.connect(self._on_view_selection)

        self.slider = ClickSlider(Qt.Horizontal)
        self.slider.setFocusPolicy(Qt.NoFocus)
        self.slider.valueChanged.connect(self._on_slider_value)
        self.slider.sliderPressed.connect(self._on_slider_pressed)
        self.slider.sliderReleased.connect(self._on_slider_released)
        self.lbl_time = QLabel("00:00:00.000 / 00:00:00")
        self.lbl_time.setMinimumWidth(190)
        self.lbl_time.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

        def tool(text, tip, slot, icon=None):
            b = QToolButton()
            if icon is not None:
                b.setIcon(self.style().standardIcon(icon))
            if text:
                b.setText(text)
                b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon if icon else Qt.ToolButtonTextOnly)
            b.setToolTip(tip)
            b.setFocusPolicy(Qt.NoFocus)
            b.setAutoRaise(False)
            b.clicked.connect(slot)
            return b

        self.btn_back5 = tool("« 5초", "5초 뒤로 (←)", lambda: self.jump(-5))
        self.btn_prev = tool("‹ 1프레임", "이전 프레임 ( , )", self.prev_frame)
        self.btn_play = tool("", "재생 / 일시정지 (Space)", self.toggle_play, QStyle.SP_MediaPlay)
        self.btn_next = tool("1프레임 ›", "다음 프레임 ( . )", self.next_frame)
        self.btn_fwd5 = tool("5초 »", "5초 앞으로 (→)", lambda: self.jump(5))

        timeline = QHBoxLayout()
        timeline.addWidget(self.slider, 1)
        timeline.addWidget(self.lbl_time)
        controls = QHBoxLayout()
        for b in (self.btn_back5, self.btn_prev, self.btn_play, self.btn_next, self.btn_fwd5):
            controls.addWidget(b)
        controls.addStretch(1)
        self.lbl_keys = QLabel("단축키: Space 재생 · ←/→ 5초 · ,/. 1프레임 · Enter 캡처")
        self.lbl_keys.setStyleSheet("color: gray;")
        controls.addWidget(self.lbl_keys)

        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(8, 8, 4, 8)
        lv.addWidget(self.view, 1)
        lv.addLayout(timeline)
        lv.addLayout(controls)

        # ---------------- 오른쪽: 설정 패널
        panel = QWidget()
        pv = QVBoxLayout(panel)
        pv.setContentsMargins(4, 8, 8, 8)

        # ① 동영상
        g_video = QGroupBox("① 동영상")
        gv = QVBoxLayout(g_video)
        self.btn_open = QPushButton("동영상 파일 열기…  (Ctrl+O)")
        self.btn_open.clicked.connect(self.open_video_dialog)
        self.lbl_video = QLabel("열린 파일 없음")
        self.lbl_video.setWordWrap(True)
        self.lbl_info = QLabel("")
        self.lbl_info.setStyleSheet("color: gray;")
        gv.addWidget(self.btn_open)
        gv.addWidget(self.lbl_video)
        gv.addWidget(self.lbl_info)
        pv.addWidget(g_video)

        # ② 캡처 영역
        g_region = QGroupBox("② 캡처 영역")
        gr = QVBoxLayout(g_region)
        hint = QLabel("미리보기에서 드래그해 지정 · 테두리를 끌면 크기 조절 · 안쪽을 끌면 이동 · 오른쪽 클릭은 해제")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray;")
        gr.addWidget(hint)
        grid = QGridLayout()
        self.spin_x, self.spin_y, self.spin_w, self.spin_h = (QSpinBox() for _ in range(4))
        for i, (label, spin) in enumerate(
            [("X", self.spin_x), ("Y", self.spin_y), ("너비", self.spin_w), ("높이", self.spin_h)]
        ):
            spin.setRange(0, 99999)
            spin.setSuffix(" px")
            spin.setKeyboardTracking(False)
            spin.valueChanged.connect(self._on_spin_changed)
            grid.addWidget(QLabel(label), i // 2, (i % 2) * 2)
            grid.addWidget(spin, i // 2, (i % 2) * 2 + 1)
        gr.addLayout(grid)
        row = QHBoxLayout()
        self.lbl_region = QLabel("전체 화면")
        self.btn_clear_sel = QPushButton("영역 해제 (전체 화면)")
        self.btn_clear_sel.clicked.connect(lambda: self.view.set_selection(None, emit=True))
        row.addWidget(self.lbl_region, 1)
        row.addWidget(self.btn_clear_sel)
        gr.addLayout(row)
        pv.addWidget(g_region)
        self.g_region = g_region

        # ③ 저장
        g_save = QGroupBox("③ 저장 위치 · 형식")
        gs = QVBoxLayout(g_save)
        row = QHBoxLayout()
        self.le_dir = QLineEdit()
        self.le_dir.setReadOnly(True)
        self.le_dir.setPlaceholderText("저장 폴더를 선택하세요")
        self.btn_dir = QPushButton("변경…")
        self.btn_dir.clicked.connect(lambda: self.ask_save_dir())
        self.btn_open_dir = QPushButton("폴더 열기")
        self.btn_open_dir.clicked.connect(self.open_save_dir)
        row.addWidget(self.le_dir, 1)
        row.addWidget(self.btn_dir)
        row.addWidget(self.btn_open_dir)
        gs.addLayout(row)
        row = QHBoxLayout()
        self.cmb_format = QComboBox()
        self.cmb_format.addItem("PNG (무손실 · 원본 화질 그대로)", "PNG")
        self.cmb_format.addItem("JPG (파일 용량 작게)", "JPG")
        self.cmb_format.currentIndexChanged.connect(self._on_format_changed)
        self.spin_quality = QSpinBox()
        self.spin_quality.setRange(50, 100)
        self.spin_quality.setValue(95)
        self.spin_quality.setPrefix("품질 ")
        row.addWidget(QLabel("형식"))
        row.addWidget(self.cmb_format, 1)
        row.addWidget(self.spin_quality)
        gs.addLayout(row)
        pv.addWidget(g_save)

        # ④ 캡처 방식
        g_mode = QGroupBox("④ 캡처 방식")
        gm = QVBoxLayout(g_mode)
        self.tabs = QTabWidget()

        tab_manual = QWidget()
        tm = QVBoxLayout(tab_manual)
        lbl = QLabel("원하는 장면으로 이동한 뒤 버튼을 누르면\n지정한 영역을 원본 해상도로 저장합니다.\n단축키: Enter 또는 C")
        lbl.setWordWrap(True)
        self.btn_capture = QPushButton("현재 장면 캡처")
        self.btn_capture.setIcon(self.style().standardIcon(QStyle.SP_DialogSaveButton))
        self.btn_capture.setMinimumHeight(44)
        self.btn_capture.clicked.connect(self.capture_current)
        tm.addWidget(lbl)
        tm.addWidget(self.btn_capture)
        tm.addStretch(1)
        self.tabs.addTab(tab_manual, "직접 지정")

        tab_interval = QWidget()
        ti = QFormLayout(tab_interval)
        self.spin_interval = QDoubleSpinBox()
        self.spin_interval.setRange(0.1, 3600)
        self.spin_interval.setDecimals(1)
        self.spin_interval.setValue(5.0)
        self.spin_interval.setSuffix(" 초마다")
        self.spin_interval.valueChanged.connect(self._update_estimate)
        self.lbl_estimate = QLabel("")
        self.btn_start_interval = QPushButton("일정 간격 자동 캡처 시작")
        self.btn_start_interval.setMinimumHeight(36)
        self.btn_start_interval.clicked.connect(lambda: self.start_auto("interval"))
        ti.addRow("캡처 간격", self.spin_interval)
        ti.addRow("예상 장수", self.lbl_estimate)
        ti.addRow(self.btn_start_interval)
        self.tabs.addTab(tab_interval, "일정 간격")

        tab_change = QWidget()
        tc = QFormLayout(tab_change)
        self.spin_sample = QDoubleSpinBox()
        self.spin_sample.setRange(0.1, 10)
        self.spin_sample.setDecimals(1)
        self.spin_sample.setSingleStep(0.1)
        self.spin_sample.setValue(0.5)
        self.spin_sample.setSuffix(" 초마다 검사")
        self.spin_threshold = QDoubleSpinBox()
        self.spin_threshold.setRange(0.5, 100)
        self.spin_threshold.setDecimals(1)
        self.spin_threshold.setSingleStep(0.5)
        self.spin_threshold.setValue(5.0)
        self.spin_threshold.setSuffix(" % 이상 바뀌면")
        self.chk_stable = QCheckBox("화면이 멈춘 뒤 저장 (전환 효과 중간 장면 방지)")
        self.chk_stable.setChecked(True)
        help_lbl = QLabel(
            "지정한 영역이 마지막으로 저장한 장면과 달라질 때만 저장합니다. "
            "값이 작을수록 작은 변화에도 저장하며, 강의 슬라이드는 3~10%를 권장합니다."
        )
        help_lbl.setWordWrap(True)
        help_lbl.setStyleSheet("color: gray;")
        self.btn_start_change = QPushButton("화면 변화 감지 캡처 시작")
        self.btn_start_change.setMinimumHeight(36)
        self.btn_start_change.clicked.connect(lambda: self.start_auto("change"))
        tc.addRow("검사 간격", self.spin_sample)
        tc.addRow("변화 기준", self.spin_threshold)
        tc.addRow(self.chk_stable)
        tc.addRow(help_lbl)
        tc.addRow(self.btn_start_change)
        self.tabs.addTab(tab_change, "화면 변화 감지")
        gm.addWidget(self.tabs)

        # 자동 캡처 구간 (일정 간격 / 변화 감지 공통)
        self.g_range = QGroupBox("자동 캡처 구간")
        gg = QGridLayout(self.g_range)
        self.te_start, self.te_end = TimeEdit(), TimeEdit()
        self.te_start.timeChanged.connect(self._update_estimate)
        self.te_end.timeChanged.connect(self._update_estimate)
        b_start_here = QPushButton("현재 위치")
        b_start_here.clicked.connect(lambda: self.current and self.te_start.set_seconds(self.current.time))
        b_end_here = QPushButton("현재 위치")
        b_end_here.clicked.connect(lambda: self.current and self.te_end.set_seconds(self.current.time))
        b_all = QPushButton("처음부터 끝까지")
        b_all.clicked.connect(self._reset_range)
        gg.addWidget(QLabel("시작"), 0, 0)
        gg.addWidget(self.te_start, 0, 1)
        gg.addWidget(b_start_here, 0, 2)
        gg.addWidget(QLabel("끝"), 1, 0)
        gg.addWidget(self.te_end, 1, 1)
        gg.addWidget(b_end_here, 1, 2)
        gg.addWidget(b_all, 2, 1, 1, 2)
        gm.addWidget(self.g_range)
        pv.addWidget(g_mode)
        self.tabs.currentChanged.connect(self._on_tab_changed)

        # 진행 상황: 패널을 스크롤해도 항상 보이도록 창 아래 상태 표시줄에 둔다.
        self.progress_box = QFrame()
        pb = QHBoxLayout(self.progress_box)
        pb.setContentsMargins(0, 0, 4, 0)
        self.lbl_progress = QLabel("")
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setFixedWidth(220)
        self.btn_stop = QPushButton("자동 캡처 중지")
        self.btn_stop.clicked.connect(self.stop_auto)
        pb.addWidget(self.lbl_progress)
        pb.addWidget(self.progress)
        pb.addWidget(self.btn_stop)
        self.statusBar().addPermanentWidget(self.progress_box)

        # 최근 저장
        g_recent = QGroupBox("최근 저장한 사진 (더블클릭하면 열기)")
        gl = QVBoxLayout(g_recent)
        self.list_saved = QListWidget()
        self.list_saved.setMinimumHeight(110)
        self.list_saved.itemDoubleClicked.connect(
            lambda item: QDesktopServices.openUrl(QUrl.fromLocalFile(item.data(Qt.UserRole)))
        )
        gl.addWidget(self.list_saved)
        pv.addWidget(g_recent, 1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidget(panel)
        scroll.setMinimumWidth(380)
        scroll.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)

        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(left)
        splitter.addWidget(scroll)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 0)
        splitter.setSizes([900, 400])
        self.setCentralWidget(splitter)
        self.resize(1320, 820)

        self._seek_timer = QTimer(self)
        self._seek_timer.setSingleShot(True)
        self._seek_timer.setInterval(30)
        self._seek_timer.timeout.connect(self._do_pending_seek)
        self._play_timer = QTimer(self)
        self._play_timer.setTimerType(Qt.PreciseTimer)
        self._play_timer.timeout.connect(self._play_tick)

    def _build_shortcuts(self) -> None:
        def add(keys, slot):
            for key in keys:
                sc = QShortcut(QKeySequence(key), self)
                sc.setContext(Qt.WindowShortcut)
                sc.activated.connect(slot)

        add([Qt.Key_Space], self.toggle_play)
        add([Qt.Key_Left], lambda: self.jump(-5))
        add([Qt.Key_Right], lambda: self.jump(5))
        add([Qt.Key_Comma], self.prev_frame)
        add([Qt.Key_Period], self.next_frame)
        add([Qt.Key_Return, Qt.Key_Enter, Qt.Key_C], self._capture_shortcut)
        add([QKeySequence.Open], self.open_video_dialog)

    # ================================================================== 설정
    def _load_settings(self) -> None:
        s = self.settings
        geo = s.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        idx = self.cmb_format.findData(s.value("format", "PNG"))
        self.cmb_format.setCurrentIndex(max(0, idx))
        self._on_format_changed()
        self.spin_quality.setValue(int(s.value("jpeg_quality", 95)))
        self.spin_interval.setValue(float(s.value("interval", 5.0)))
        self.spin_sample.setValue(float(s.value("sample_step", 0.5)))
        self.spin_threshold.setValue(float(s.value("threshold", 5.0)))
        self.chk_stable.setChecked(str(s.value("stable", "true")).lower() == "true")
        self.tabs.setCurrentIndex(int(s.value("tab", 0)))

    def _save_settings(self) -> None:
        s = self.settings
        s.setValue("geometry", self.saveGeometry())
        s.setValue("format", self.cmb_format.currentData())
        s.setValue("jpeg_quality", self.spin_quality.value())
        s.setValue("interval", self.spin_interval.value())
        s.setValue("sample_step", self.spin_sample.value())
        s.setValue("threshold", self.spin_threshold.value())
        s.setValue("stable", "true" if self.chk_stable.isChecked() else "false")
        s.setValue("tab", self.tabs.currentIndex())
        if self.save_dir:
            s.setValue("save_dir", str(self.save_dir))

    # ================================================================== 시작 / 저장 폴더
    def _startup(self, initial_video: str | None) -> None:
        self.ask_save_dir(initial=True)
        if initial_video:
            self.open_video(initial_video)

    def ask_save_dir(self, initial: bool = False) -> Path | None:
        start = str(self.save_dir or self.settings.value("save_dir", "") or "")
        if not start or not Path(start).is_dir():
            start = QStandardPaths.writableLocation(QStandardPaths.PicturesLocation)
        folder = QFileDialog.getExistingDirectory(self, "캡처한 사진을 저장할 폴더를 선택하세요", start)
        if folder:
            self.save_dir = Path(folder)
            self.le_dir.setText(str(self.save_dir))
            self.le_dir.setToolTip(str(self.save_dir))
            self.settings.setValue("save_dir", folder)
            self.statusBar().showMessage(f"저장 위치: {folder}", 5000)
        elif initial:
            self.statusBar().showMessage("저장 폴더를 선택하지 않았습니다. 캡처할 때 다시 물어봅니다.")
        return self.save_dir

    def _ensure_save_dir(self) -> Path | None:
        if self.save_dir is None:
            QMessageBox.information(self, APP_NAME, "먼저 사진을 저장할 폴더를 선택해 주세요.")
            self.ask_save_dir()
        return self.save_dir

    def open_save_dir(self) -> None:
        if self.save_dir is None:
            self.ask_save_dir()
        if self.save_dir is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.save_dir)))

    def _saver(self) -> ImageSaver:
        return ImageSaver(
            folder=self.save_dir,
            video_name=self.video_path.stem if self.video_path else "capture",
            fmt=self.cmb_format.currentData(),
            jpeg_quality=self.spin_quality.value(),
        )

    def _on_format_changed(self, *_):
        self.spin_quality.setVisible(self.cmb_format.currentData() == "JPG")

    # ================================================================== 동영상 열기
    def open_video_dialog(self) -> None:
        start = str(self.settings.value("video_dir", "") or "")
        if not start or not Path(start).is_dir():
            start = QStandardPaths.writableLocation(QStandardPaths.DownloadLocation)
        path, _ = QFileDialog.getOpenFileName(self, "동영상 파일 열기", start, VIDEO_FILTER)
        if path:
            self.open_video(path)

    def open_video(self, path: str | Path) -> bool:
        self.stop_playback()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        error = None
        try:
            reader = VideoReader(path)
            first = reader.read_next()
        except Exception as exc:  # 손상된 파일, 지원하지 않는 형식 등
            error = exc
        finally:
            QApplication.restoreOverrideCursor()
        if error is not None:
            detail = str(error) if isinstance(error, VideoOpenError) else f"{type(error).__name__}: {error}"
            QMessageBox.warning(self, "동영상을 열 수 없음", f"{Path(path).name}\n\n{detail}")
            return False

        if self.reader is not None:
            self.reader.close()
        self.reader = reader
        self.video_path = Path(path)
        self.settings.setValue("video_dir", str(self.video_path.parent))

        self._show_frame(first)  # 해상도가 같으면 이전 영역을 그대로 유지한다.
        duration_ms = int(reader.duration * 1000)
        self.slider.blockSignals(True)
        self.slider.setRange(0, max(0, duration_ms))
        self.slider.setSingleStep(max(1, int(reader.frame_duration * 1000)))
        self.slider.setPageStep(5000)
        self.slider.blockSignals(False)
        max_time = QTime(0, 0).addMSecs(min(duration_ms, 86_399_999))
        for te in (self.te_start, self.te_end):
            te.setTimeRange(QTime(0, 0), max_time)
        self._reset_range()

        self.lbl_video.setText(self.video_path.name)
        self.lbl_video.setToolTip(str(self.video_path))
        self.lbl_info.setText(
            f"원본 해상도 {reader.width} × {reader.height}  ·  {reader.fps:.3g} fps  ·  길이 {fmt_time(reader.duration)}"
        )
        self.setWindowTitle(f"{self.video_path.name} - {APP_NAME}")
        self._set_video_loaded(True)
        self._sync_spins(self.view.selection())
        self.view.setFocus()
        self.statusBar().showMessage("영상을 열었습니다. 미리보기 화면에서 캡처할 영역을 드래그하세요.")
        return True

    def _set_video_loaded(self, loaded: bool) -> None:
        for w in (
            self.g_region, self.btn_capture, self.btn_start_interval, self.btn_start_change,
            self.g_range, self.slider, self.btn_back5, self.btn_prev, self.btn_play,
            self.btn_next, self.btn_fwd5,
        ):
            w.setEnabled(loaded)
        if loaded and self.worker is not None:
            self._set_job_running(True)
        self._on_tab_changed(self.tabs.currentIndex())

    def _reset_range(self) -> None:
        if self.reader is not None:
            self.te_start.set_seconds(0)
            self.te_end.set_seconds(self.reader.duration)
        self._update_estimate()

    # ================================================================== 드래그 앤 드롭
    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if urls and urls[0].isLocalFile():
            event.acceptProposedAction()

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if urls and urls[0].isLocalFile():
            event.acceptProposedAction()
            QTimer.singleShot(0, lambda: self.open_video(urls[0].toLocalFile()))

    # ================================================================== 영역
    def _on_view_selection(self, region: Region | None) -> None:
        self._sync_spins(region)

    def _sync_spins(self, region: Region | None) -> None:
        size = self.view.image_size()
        if size is None:
            return
        r = region or Region(0, 0, *size)
        for spin, value, maximum in (
            (self.spin_x, r.x, size[0] - 1),
            (self.spin_y, r.y, size[1] - 1),
            (self.spin_w, r.w, size[0]),
            (self.spin_h, r.h, size[1]),
        ):
            spin.blockSignals(True)
            spin.setRange(0 if spin in (self.spin_x, self.spin_y) else 1, maximum)
            spin.setValue(value)
            spin.blockSignals(False)
        if region is None:
            self.lbl_region.setText(f"전체 화면 ({size[0]} × {size[1]})")
        else:
            self.lbl_region.setText(f"저장 크기 {region.w} × {region.h} px")

    def _on_spin_changed(self, *_):
        size = self.view.image_size()
        if size is None:
            return
        region = Region(self.spin_x.value(), self.spin_y.value(), self.spin_w.value(), self.spin_h.value())
        region = region.clamped(*size)
        if region == Region(0, 0, *size):
            region = None
        self.view.set_selection(region)
        self._sync_spins(self.view.selection())

    # ================================================================== 탐색 / 재생
    def _show_frame(self, frame) -> None:
        self.current = frame
        self.view.set_frame(frame.rgb())
        self._update_time_ui()

    def _update_time_ui(self) -> None:
        if self.current is None or self.reader is None:
            return
        t = self.current.time
        if not self.slider.isSliderDown():
            self.slider.blockSignals(True)
            self.slider.setValue(int(round(t * 1000)))
            self.slider.blockSignals(False)
        self.lbl_time.setText(f"{fmt_time(t, ms=True)} / {fmt_time(self.reader.duration)}")

    def seek(self, t: float, exact: bool = True) -> None:
        if self.reader is None:
            return
        slow = exact and (self.current is None or abs(t - self.current.time) > 4)
        if slow:
            QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            frame = self.reader.frame_at(t, exact=exact)
        except Exception as exc:
            self.statusBar().showMessage(f"이동하지 못했습니다: {exc}", 5000)
            return
        finally:
            if slow:
                QApplication.restoreOverrideCursor()
        self._show_frame(frame)
        self._reset_play_clock()

    def _on_slider_value(self, value: int) -> None:
        self._pending_seek = value / 1000.0
        if not self._seek_timer.isActive():
            self._seek_timer.start()

    def _do_pending_seek(self) -> None:
        self.seek(self._pending_seek, exact=not self.slider.isSliderDown())

    def _on_slider_pressed(self) -> None:
        self._was_playing = self._play_timer.isActive()
        self.stop_playback()

    def _on_slider_released(self) -> None:
        self._seek_timer.stop()
        self.seek(self.slider.value() / 1000.0, exact=True)
        if self._was_playing:
            self.start_playback()

    def jump(self, delta: float) -> None:
        if self.current is not None:
            self.seek(self.current.time + delta)

    def prev_frame(self) -> None:
        if self.current is not None and self.reader is not None:
            self.stop_playback()
            self.seek(self.current.time - self.reader.frame_duration * 0.5)

    def next_frame(self) -> None:
        if self.reader is None:
            return
        self.stop_playback()
        frame = self.reader.read_next()
        if frame is not None:
            self._show_frame(frame)

    def toggle_play(self) -> None:
        if self._play_timer.isActive():
            self.stop_playback()
        else:
            self.start_playback()

    def start_playback(self) -> None:
        if self.reader is None or self.current is None:
            return
        if self.current.time >= self.reader.duration - self.reader.frame_duration * 1.5:
            self.seek(0)
        self._reset_play_clock()
        self._play_timer.start(max(5, int(1000 * self.reader.frame_duration)))
        self.btn_play.setIcon(self.style().standardIcon(QStyle.SP_MediaPause))

    def stop_playback(self) -> None:
        self._play_timer.stop()
        self.btn_play.setIcon(self.style().standardIcon(QStyle.SP_MediaPlay))

    def _reset_play_clock(self) -> None:
        if self.current is not None:
            self._play_t0 = self.current.time
            self._play_wall0 = time.monotonic()

    def _play_tick(self) -> None:
        target = self._play_t0 + (time.monotonic() - self._play_wall0)
        frame = None
        for _ in range(60):  # 디코딩이 늦으면 몇 프레임 건너뛰며 따라간다.
            nxt = self.reader.read_next()
            if nxt is None:
                break
            frame = nxt
            if nxt.time >= target - self.reader.frame_duration * 0.5:
                break
        if frame is None:
            self.stop_playback()
            return
        self._show_frame(frame)

    # ================================================================== 직접 캡처
    def _capture_shortcut(self) -> None:
        focus = QApplication.focusWidget()
        if isinstance(focus, (QAbstractSpinBox, QLineEdit)):
            self.view.setFocus()  # 숫자 입력 중 Enter는 입력 확정으로만 쓴다.
            return
        self.capture_current()

    def capture_current(self) -> None:
        if self.current is None:
            return
        if self._ensure_save_dir() is None:
            return
        region = self.view.selection()
        image = crop(self.current.rgb(), region)
        try:
            path = self._saver().save(image, self.current.time)
        except OSError as exc:
            QMessageBox.warning(self, "저장 실패", f"사진을 저장하지 못했습니다.\n{exc}")
            return
        self._add_saved(path)
        self.view.flash()
        h, w = image.shape[:2]
        self.statusBar().showMessage(f"저장했습니다: {path.name}  ({w} × {h} px)", 6000)

    def _add_saved(self, path: Path) -> None:
        item = QListWidgetItem(path.name)
        item.setData(Qt.UserRole, str(path))
        item.setToolTip(str(path))
        self.list_saved.insertItem(0, item)
        while self.list_saved.count() > 300:
            self.list_saved.takeItem(self.list_saved.count() - 1)

    # ================================================================== 자동 캡처
    def _on_tab_changed(self, index: int) -> None:
        self.g_range.setVisible(index != 0)  # 구간은 자동 캡처에서만 쓴다.
        self.g_range.setEnabled(self.reader is not None)
        self._update_estimate()

    def _update_estimate(self, *_):
        start, end, step = self.te_start.seconds(), self.te_end.seconds(), self.spin_interval.value()
        if self.reader is None or end <= start:
            self.lbl_estimate.setText("-")
            return
        count = int((end - start) / step + 1e-9) + 1
        self.lbl_estimate.setText(f"약 {count:,}장")

    def start_auto(self, mode: str) -> None:
        if self.worker is not None or self.reader is None:
            return
        if self._ensure_save_dir() is None:
            return
        start, end = self.te_start.seconds(), self.te_end.seconds()
        if end <= start:
            QMessageBox.warning(self, APP_NAME, "구간의 끝 시각이 시작 시각보다 뒤여야 합니다.")
            return
        step = self.spin_interval.value() if mode == "interval" else self.spin_sample.value()
        if mode == "interval":
            count = int((end - start) / step + 1e-9) + 1
            if count > 1000 and QMessageBox.question(
                self, APP_NAME, f"약 {count:,}장의 사진이 저장됩니다. 계속할까요?"
            ) != QMessageBox.Yes:
                return
        self.stop_playback()
        job = CaptureJob(
            mode=mode,
            video_path=self.video_path,
            region=self.view.selection(),
            saver=self._saver(),
            start=start,
            end=end,
            step=step,
            threshold=self.spin_threshold.value(),
            wait_until_stable=self.chk_stable.isChecked(),
        )
        self._job_saved = 0
        self.worker = CaptureWorker(job, self)
        self.worker.progress.connect(self._on_job_progress)
        self.worker.saved.connect(self._on_job_saved)
        self.worker.failed.connect(self._on_job_failed)
        self.worker.finished_job.connect(self._on_job_finished)
        self._set_job_running(True)
        self.progress.setValue(0)
        self.lbl_progress.setText("준비 중…")
        self.worker.start()

    def stop_auto(self) -> None:
        if self.worker is not None:
            self.worker.cancel()
            self.btn_stop.setEnabled(False)
            self.lbl_progress.setText("중지하는 중…")

    def _set_job_running(self, running: bool) -> None:
        self.progress_box.setVisible(running)
        self.btn_stop.setEnabled(running)
        loaded = self.reader is not None
        self.btn_start_interval.setEnabled(loaded and not running)
        self.btn_start_change.setEnabled(loaded and not running)
        self.btn_dir.setEnabled(not running)

    def _on_job_progress(self, fraction: float) -> None:
        self.progress.setValue(int(fraction * 1000))
        self.lbl_progress.setText(f"진행 {fraction * 100:.0f}%  ·  {self._job_saved}장 저장")

    def _on_job_saved(self, path: str) -> None:
        self._job_saved += 1
        self._add_saved(Path(path))

    def _on_job_failed(self, message: str) -> None:
        QMessageBox.warning(self, "자동 캡처 오류", f"자동 캡처 중 문제가 생겼습니다.\n{message}")

    def _on_job_finished(self, count: int, cancelled: bool) -> None:
        worker, self.worker = self.worker, None
        if worker is not None:
            worker.wait()
            worker.deleteLater()
        self._set_job_running(False)
        text = f"{'중지했습니다' if cancelled else '자동 캡처를 마쳤습니다'}. 사진 {self._job_saved}장을 저장했습니다."
        self.statusBar().showMessage(text, 10000)
        box = QMessageBox(QMessageBox.Information, APP_NAME, text, parent=self)
        open_btn = box.addButton("저장 폴더 열기", QMessageBox.ActionRole)
        box.addButton("확인", QMessageBox.AcceptRole)
        box.exec()
        if box.clickedButton() is open_btn:
            self.open_save_dir()

    # ================================================================== 종료
    def closeEvent(self, event):
        if self.worker is not None:
            answer = QMessageBox.question(self, APP_NAME, "자동 캡처가 진행 중입니다. 중지하고 종료할까요?")
            if answer != QMessageBox.Yes:
                event.ignore()
                return
            self.worker.finished_job.disconnect(self._on_job_finished)
            self.worker.cancel()
            self.worker.wait(10000)
        self.stop_playback()
        self._save_settings()
        if self.reader is not None:
            self.reader.close()
        super().closeEvent(event)
