"""동영상 파일에서 원본 해상도 프레임을 읽어오는 모듈 (PyAV/FFmpeg 기반).

화면을 찍는 방식이 아니라 파일을 직접 디코딩하므로, 모니터 해상도나 플레이어
창 크기와 상관없이 영상에 담긴 원본 픽셀을 그대로 얻을 수 있다.
"""

from __future__ import annotations

from pathlib import Path

import av
import numpy as np

try:  # PyAV 버전에 따라 없을 수 있다.
    from av.video.reformatter import ColorRange, Interpolation

    # 크로마(색) 정보를 정밀하게 복원하는 변환 옵션
    _HQ_INTERPOLATION = (
        Interpolation.BICUBIC | Interpolation.FULL_CHR_H_INT | Interpolation.ACCURATE_RND
    )
except Exception:  # pragma: no cover - 구버전 PyAV
    ColorRange = None
    _HQ_INTERPOLATION = None

_COLORSPACE_UNSPECIFIED = 2
_RANGE_NAMES = {1: "MPEG", 2: "JPEG"}

# 현재 위치에서 이 시간(초) 이내로 앞쪽이면 탐색(seek) 대신 이어서 디코딩한다.
FORWARD_DECODE_LIMIT = 4.0
# 시간 비교 시 부동소수점 오차 허용치(초)
TIME_TOLERANCE = 1e-4


class VideoOpenError(Exception):
    """동영상을 열 수 없을 때 발생한다."""


def _av_open(path: Path):
    try:
        # 구버전 PyAV: 깨진 메타데이터(제목 등) 때문에 열기가 실패하지 않게 한다.
        return av.open(str(path), metadata_errors="replace")
    except TypeError:
        return av.open(str(path))  # 최신 PyAV에는 이 옵션이 없다.


_hq_conversion_ok = _HQ_INTERPOLATION is not None


def _to_rgb(frame: av.VideoFrame) -> np.ndarray:
    """프레임을 원본 해상도의 RGB 배열(H x W x 3, uint8)로 변환한다."""
    global _hq_conversion_ok
    if _hq_conversion_ok:
        kwargs = {
            "format": "rgb24",
            "interpolation": _HQ_INTERPOLATION,
            "dst_color_range": ColorRange.JPEG,
        }
        if frame.colorspace in (None, _COLORSPACE_UNSPECIFIED):
            # 색 공간 정보가 없는 영상은 일반 동영상 플레이어와 같은 규칙으로 추정한다.
            hd = frame.width >= 1280 or frame.height > 576
            kwargs["src_colorspace"] = "itu709" if hd else "itu601"
        range_name = _RANGE_NAMES.get(int(frame.color_range or 0))
        if range_name:
            kwargs["src_color_range"] = getattr(ColorRange, range_name)
        try:
            return frame.to_ndarray(**kwargs)
        except Exception:
            _hq_conversion_ok = False
    return frame.to_ndarray(format="rgb24")


class Frame:
    """디코딩된 한 프레임. 이미지 변환은 필요할 때만 하고 결과를 보관한다."""

    __slots__ = ("time", "_av", "_quarter_turns", "_rgb")

    def __init__(self, av_frame: av.VideoFrame, time: float, quarter_turns: int):
        self.time = time  # 영상 시작 기준 초
        self._av = av_frame
        self._quarter_turns = quarter_turns  # 반시계 방향 90도 회전 횟수
        self._rgb: np.ndarray | None = None

    @property
    def size(self) -> tuple[int, int]:
        """회전을 반영한 (너비, 높이)."""
        w, h = self._av.width, self._av.height
        return (h, w) if self._quarter_turns % 2 else (w, h)

    def rgb(self) -> np.ndarray:
        """회전을 반영한 원본 해상도 RGB 배열."""
        if self._rgb is None:
            arr = _to_rgb(self._av)
            if self._quarter_turns:
                arr = np.ascontiguousarray(np.rot90(arr, self._quarter_turns))
            self._rgb = arr
        return self._rgb

    def gray_scaled(self, scale: float) -> np.ndarray:
        """축소한 흑백 이미지(변화 감지용). scale은 회전 후 기준 배율."""
        if self._rgb is not None and scale >= 1:
            return self._rgb.mean(axis=2).astype(np.float32)
        w = max(1, round(self._av.width * scale))
        h = max(1, round(self._av.height * scale))
        try:
            small = self._av.reformat(width=w, height=h, format="gray", interpolation="AREA")
        except Exception:
            small = self._av.reformat(width=w, height=h, format="gray")
        arr = small.to_ndarray()
        if arr.ndim == 3:
            arr = arr[..., 0]
        if self._quarter_turns:
            arr = np.rot90(arr, self._quarter_turns)
        return np.ascontiguousarray(arr, dtype=np.float32)


class VideoReader:
    """원하는 시각의 프레임을 정확하게 꺼내 주는 동영상 리더.

    한 객체는 한 스레드에서만 사용해야 한다.
    """

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._container = None
        self._open()
        self.duration = self._find_duration()
        first = self._read()
        if first is None:
            self.close()
            raise VideoOpenError("영상 프레임을 읽을 수 없습니다. 손상되었거나 지원하지 않는 파일입니다.")
        self.width, self.height = first.size
        self.current: Frame | None = None
        self._pushback = first  # 첫 프레임은 read_next()에서 다시 돌려준다.

    # ------------------------------------------------------------------ 열기
    def _open(self) -> None:
        try:
            container = _av_open(self.path)
        except (av.FFmpegError, OSError, UnicodeError, ValueError) as exc:
            raise VideoOpenError(f"동영상 파일을 열 수 없습니다.\n{exc}") from exc
        if not container.streams.video:
            container.close()
            raise VideoOpenError("이 파일에는 영상 트랙이 없습니다.")
        self._container = container
        stream = container.streams.video[0]
        stream.thread_type = "AUTO"  # 여러 CPU 코어로 디코딩
        self._stream = stream
        self._time_base = stream.time_base
        self._start = float(stream.start_time * self._time_base) if stream.start_time is not None else 0.0
        rate = stream.average_rate or stream.guessed_rate or stream.base_rate
        fps = float(rate) if rate else 0.0
        self.fps = fps if 0 < fps < 1000 else 30.0
        self.frame_duration = 1.0 / self.fps
        self._quarter_turns: int | None = None
        self._frames = self._decode_iter()
        self._pushback: Frame | None = None
        self._last_time: float | None = None

    def _find_duration(self) -> float:
        stream = self._stream
        if stream.duration:
            return max(0.0, float(stream.duration * self._time_base))
        if self._container.duration:
            return max(0.0, self._container.duration / av.time_base)
        # 길이 정보가 없는 파일(브라우저 녹화본 등): 패킷만 훑어서 마지막 시각을 구한다.
        last = 0.0
        try:
            with _av_open(self.path) as probe:
                for packet in probe.demux(probe.streams.video[0]):
                    if packet.pts is not None:
                        end = packet.pts + (packet.duration or 0)
                        last = max(last, float(end * packet.time_base) - self._start)
        except av.FFmpegError:
            pass
        return last

    def close(self) -> None:
        if self._container is not None:
            self._container.close()
            self._container = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ------------------------------------------------------------------ 디코딩
    def _decode_iter(self):
        for packet in self._container.demux(self._stream):
            try:
                frames = packet.decode()
            except av.FFmpegError:
                continue  # 손상된 패킷은 건너뛴다.
            yield from frames

    def _wrap(self, av_frame: av.VideoFrame) -> Frame:
        if self._quarter_turns is None:
            rotation = getattr(av_frame, "rotation", None)
            if rotation is None:
                try:
                    rotation = -int(self._stream.metadata.get("rotate", 0))
                except ValueError:
                    rotation = 0
            self._quarter_turns = int(round(rotation / 90.0)) % 4
        t = av_frame.time
        if t is None:
            t = 0.0 if self._last_time is None else self._last_time + self.frame_duration
        else:
            t -= self._start
        return Frame(av_frame, t, self._quarter_turns)

    def _read(self) -> Frame | None:
        if self._pushback is not None:
            frame, self._pushback = self._pushback, None
            return frame
        try:
            av_frame = next(self._frames)
        except StopIteration:
            return None
        except av.FFmpegError:
            return None  # 파일 끝부분 손상 등: 끝으로 간주
        frame = self._wrap(av_frame)
        self._last_time = frame.time
        return frame

    def _seek(self, t: float) -> None:
        pts = int((t + self._start) / self._time_base)
        try:
            self._container.seek(pts, stream=self._stream, backward=True, any_frame=False)
        except av.FFmpegError:
            # 탐색을 지원하지 않는 파일: 처음부터 다시 연다.
            self.close()
            self._open()
            return
        self._frames = self._decode_iter()
        self._pushback = None
        self._last_time = None

    # ------------------------------------------------------------------ 공개 API
    def read_next(self) -> Frame | None:
        """바로 다음 프레임. 영상 끝이면 None."""
        frame = self._read()
        if frame is not None:
            self.current = frame
        return frame

    def frame_at(self, t: float, exact: bool = True) -> Frame:
        """t초 시점에 화면에 보이는 프레임(시각이 t 이하인 마지막 프레임).

        exact=False면 가까운 키프레임을 빠르게 돌려준다(슬라이더 미리보기용).
        """
        t = min(max(0.0, t), self.duration) if self.duration > 0 else max(0.0, t)
        cur = self.current
        if (
            exact
            and cur is not None
            and cur.time <= t + TIME_TOLERANCE
            and t - cur.time <= FORWARD_DECODE_LIMIT
        ):
            return self._decode_forward(cur, t)

        target = t
        for backoff in (0.0, 1.0, 3.0, 10.0):
            target = max(0.0, t - backoff)
            self._seek(target)
            first = self._read()
            if first is None:
                if target == 0.0:
                    break
                continue
            if not exact or first.time <= t + TIME_TOLERANCE or target == 0.0:
                break
            # 탐색 결과가 목표보다 뒤에 떨어졌다: 더 앞에서 다시 시도한다.
        else:
            first = None

        if first is None:
            # 탐색이 전혀 안 되는 경우: 처음부터 순서대로 읽는다.
            self.close()
            self._open()
            first = self._read()
            if first is None:
                raise VideoOpenError("영상 프레임을 읽을 수 없습니다.")
        if not exact:
            self.current = first
            return first
        return self._decode_forward(first, t)

    def _decode_forward(self, best: Frame, t: float) -> Frame:
        while True:
            nxt = self._read()
            if nxt is None:
                break
            if nxt.time > t + TIME_TOLERANCE:
                self._pushback = nxt
                break
            best = nxt
        self.current = best
        return best
