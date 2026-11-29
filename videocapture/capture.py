"""캡처 영역 자르기, 이미지 저장, 자동 캡처(일정 간격 / 화면 변화 감지) 로직.

GUI와 분리되어 있어 단독으로 테스트할 수 있다.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image

from .video_reader import Frame, VideoReader

FORMATS = {"PNG": "png", "JPG": "jpg"}


@dataclass(frozen=True)
class Region:
    """원본 영상 픽셀 기준의 캡처 영역."""

    x: int
    y: int
    w: int
    h: int

    def clamped(self, width: int, height: int) -> "Region | None":
        x0 = min(max(0, self.x), width)
        y0 = min(max(0, self.y), height)
        x1 = min(max(0, self.x + self.w), width)
        y1 = min(max(0, self.y + self.h), height)
        if x1 - x0 < 1 or y1 - y0 < 1:
            return None
        return Region(x0, y0, x1 - x0, y1 - y0)


def crop(image: np.ndarray, region: Region | None) -> np.ndarray:
    """영역만 잘라낸다. region이 None이면 전체 화면."""
    if region is None:
        return image
    h, w = image.shape[:2]
    r = region.clamped(w, h)
    if r is None:
        return image
    return np.ascontiguousarray(image[r.y : r.y + r.h, r.x : r.x + r.w])


# ---------------------------------------------------------------------- 저장
_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_stem(name: str) -> str:
    """Windows 파일 이름에 쓸 수 없는 문자를 정리한다."""
    stem = _INVALID_CHARS.sub("_", name).strip().rstrip(". ")
    return (stem or "capture")[:80]


def timestamp_label(t: float) -> str:
    """12분 34.5초 -> '00-12-34-500' (시-분-초-밀리초, 파일 이름용)."""
    total_ms = max(0, int(round(t * 1000)))
    h, rem = divmod(total_ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}-{m:02d}-{s:02d}-{ms:03d}"


def unique_path(folder: Path, stem: str, ext: str) -> Path:
    path = folder / f"{stem}.{ext}"
    n = 2
    while path.exists():
        path = folder / f"{stem} ({n}).{ext}"
        n += 1
    return path


@dataclass
class ImageSaver:
    """캡처 이미지를 '영상이름_시-분-초-밀리초.png' 형식으로 저장한다."""

    folder: Path
    video_name: str
    fmt: str = "PNG"
    jpeg_quality: int = 95

    def save(self, image: np.ndarray, t: float) -> Path:
        self.folder.mkdir(parents=True, exist_ok=True)
        ext = FORMATS.get(self.fmt, "png")
        path = unique_path(self.folder, f"{safe_stem(self.video_name)}_{timestamp_label(t)}", ext)
        pil = Image.fromarray(image, "RGB")
        if ext == "jpg":
            # subsampling=0: 색 정보를 줄이지 않아 글자 테두리가 번지지 않는다.
            pil.save(path, "JPEG", quality=int(self.jpeg_quality), subsampling=0, optimize=True)
        else:
            pil.save(path, "PNG", compress_level=4)
        return path


# ---------------------------------------------------------------------- 자동 캡처
def sample_times(start: float, end: float, step: float) -> list[float]:
    """start부터 end까지 step 간격의 시각 목록 (end 포함)."""
    if step <= 0 or end < start:
        return []
    count = int(math.floor((end - start) / step + 1e-9)) + 1
    return [start + i * step for i in range(count)]


def region_signature(frame: Frame, region: Region | None, target: int = 192) -> np.ndarray:
    """변화 감지용으로 영역을 작게 줄인 흑백 이미지."""
    fw, fh = frame.size
    r = (region.clamped(fw, fh) if region else None) or Region(0, 0, fw, fh)
    scale = min(1.0, target / max(r.w, r.h))
    gray = frame.gray_scaled(scale)
    gh, gw = gray.shape
    sx, sy = gw / fw, gh / fh
    x0, y0 = int(r.x * sx), int(r.y * sy)
    x1 = max(x0 + 1, int(math.ceil((r.x + r.w) * sx)))
    y1 = max(y0 + 1, int(math.ceil((r.y + r.h) * sy)))
    return gray[y0:y1, x0:x1]


class ChangeDetector:
    """영역 화면이 '충분히' 바뀌었는지 판단한다.

    threshold_percent: 마지막으로 저장한 장면과 비교해 화면의 몇 % 이상이 바뀌면 새 장면으로 본다.
    wait_until_stable: 바뀐 뒤 화면이 멈췄을 때(전환 효과가 끝났을 때) 저장한다.
    """

    def __init__(self, threshold_percent: float = 5.0, wait_until_stable: bool = True, pixel_delta: float = 20.0):
        self.threshold = float(threshold_percent)
        self.stable_threshold = max(0.1, self.threshold * 0.3)
        self.wait_until_stable = wait_until_stable
        self.pixel_delta = pixel_delta
        self._saved: np.ndarray | None = None
        self._prev: np.ndarray | None = None

    def changed_percent(self, a: np.ndarray, b: np.ndarray) -> float:
        if a.shape != b.shape:
            return 100.0
        return float(np.count_nonzero(np.abs(a - b) > self.pixel_delta)) * 100.0 / a.size

    def feed(self, signature: np.ndarray) -> bool:
        """이번 장면을 저장해야 하면 True."""
        prev, self._prev = self._prev, signature
        if self._saved is None:
            self._saved = signature
            return True
        if self.changed_percent(signature, self._saved) < self.threshold:
            return False
        if self.wait_until_stable and (
            prev is None or self.changed_percent(signature, prev) >= self.stable_threshold
        ):
            return False  # 아직 화면이 움직이는 중
        self._saved = signature
        return True


ProgressFn = Callable[[float, "Path | None"], None]
StopFn = Callable[[], bool]


def run_interval_capture(
    reader: VideoReader,
    region: Region | None,
    saver: ImageSaver,
    start: float,
    end: float,
    step: float,
    should_stop: StopFn = lambda: False,
    on_progress: ProgressFn = lambda f, p: None,
) -> int:
    """start~end 구간을 step초 간격으로 캡처한다. 저장한 장수를 돌려준다."""
    count = 0
    last_time = None
    span = max(end - start, 1e-9)
    for t in sample_times(start, end, step):
        if should_stop():
            break
        frame = reader.frame_at(t)
        if last_time is not None and abs(frame.time - last_time) < 1e-6:
            continue  # 간격이 프레임 길이보다 짧아 같은 프레임이 다시 나온 경우
        last_time = frame.time
        path = saver.save(crop(frame.rgb(), region), frame.time)
        count += 1
        on_progress(min(1.0, (t - start) / span), path)
    on_progress(1.0, None)
    return count


def run_change_capture(
    reader: VideoReader,
    region: Region | None,
    saver: ImageSaver,
    start: float,
    end: float,
    step: float,
    detector: ChangeDetector,
    should_stop: StopFn = lambda: False,
    on_progress: ProgressFn = lambda f, p: None,
) -> int:
    """start~end 구간을 step초마다 검사해 화면이 바뀐 장면만 저장한다."""
    count = 0
    last_time = None
    span = max(end - start, 1e-9)
    for t in sample_times(start, end, step):
        if should_stop():
            break
        frame = reader.frame_at(t)
        if last_time is not None and abs(frame.time - last_time) < 1e-6:
            continue
        last_time = frame.time
        path = None
        if detector.feed(region_signature(frame, region)):
            path = saver.save(crop(frame.rgb(), region), frame.time)
            count += 1
        on_progress(min(1.0, (t - start) / span), path)
    on_progress(1.0, None)
    return count
