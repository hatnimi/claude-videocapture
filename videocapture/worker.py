"""자동 캡처를 화면이 멈추지 않도록 별도 스레드에서 실행한다."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from .capture import ChangeDetector, ImageSaver, Region, run_change_capture, run_interval_capture
from .video_reader import VideoReader


@dataclass
class CaptureJob:
    mode: str  # "interval" 또는 "change"
    video_path: Path
    region: Region | None
    saver: ImageSaver
    start: float
    end: float
    step: float
    threshold: float = 5.0
    wait_until_stable: bool = True


class CaptureWorker(QThread):
    progress = Signal(float)  # 0.0 ~ 1.0
    saved = Signal(str)  # 저장한 파일 경로
    failed = Signal(str)
    finished_job = Signal(int, bool)  # 저장 장수, 사용자가 중지했는지

    def __init__(self, job: CaptureJob, parent=None):
        super().__init__(parent)
        self.job = job
        self._stop = threading.Event()
        self._last_emit = 0.0

    def cancel(self) -> None:
        self._stop.set()

    def _on_progress(self, fraction: float, path: Path | None) -> None:
        if path is not None:
            self.saved.emit(str(path))
        now = time.monotonic()
        if path is not None or fraction >= 1.0 or now - self._last_emit > 0.1:
            self._last_emit = now
            self.progress.emit(fraction)

    def run(self) -> None:
        job = self.job
        count = 0
        try:
            with VideoReader(job.video_path) as reader:
                if job.mode == "interval":
                    count = run_interval_capture(
                        reader, job.region, job.saver, job.start, job.end, job.step,
                        self._stop.is_set, self._on_progress,
                    )
                else:
                    detector = ChangeDetector(job.threshold, job.wait_until_stable)
                    count = run_change_capture(
                        reader, job.region, job.saver, job.start, job.end, job.step, detector,
                        self._stop.is_set, self._on_progress,
                    )
        except Exception as exc:  # 디스크 가득 참, 권한 없음 등
            self.failed.emit(f"{type(exc).__name__}: {exc}")
        self.finished_job.emit(count, self._stop.is_set())
