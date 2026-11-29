"""빌드한 exe 점검: `VideoRegionCapture.exe --self-test <결과 폴더>`

사람이 조작하지 않아도 끝나도록 대화상자를 띄우지 않고 다음을 확인한다.
- 한글 폴더/파일 이름의 동영상 열기, 정확한 시점 이동
- 영역 자르기 + 원본 해상도 저장, 화면 변화 감지
- 실제 메인 창을 띄워 '현재 장면 캡처'까지 수행하고 창 스크린샷 저장
결과는 <결과 폴더>/report.txt 에 쓰고, 모두 통과하면 종료 코드 0을 돌려준다.
"""

from __future__ import annotations

import platform
import sys
import traceback
from fractions import Fraction
from pathlib import Path

import av
import numpy as np

SEGMENT_COLORS = [(200, 40, 40), (40, 160, 60), (40, 70, 200), (230, 200, 40)]


def make_sample_video(path: Path, width=1280, height=720, fps=30, seconds_per_segment=1.0) -> None:
    """색이 1초마다 바뀌고 모서리에 프레임 번호 막대가 있는 테스트 영상."""
    path.parent.mkdir(parents=True, exist_ok=True)
    frames_per_segment = int(fps * seconds_per_segment)
    total = frames_per_segment * len(SEGMENT_COLORS)
    last_error = None
    for codec in ("libx264", "h264", "mpeg4"):
        try:
            with av.open(str(path), "w") as out:
                stream = out.add_stream(codec, rate=fps)
                stream.width, stream.height = width, height
                stream.pix_fmt = "yuv420p"
                stream.time_base = Fraction(1, fps)
                for i in range(total):
                    img = np.empty((height, width, 3), np.uint8)
                    img[:] = SEGMENT_COLORS[i // frames_per_segment]
                    img[height - 40 :, : int(width * (i + 1) / total)] = 255  # 진행 막대
                    frame = av.VideoFrame.from_ndarray(img, format="rgb24")
                    for packet in stream.encode(frame):
                        out.mux(packet)
                for packet in stream.encode():
                    out.mux(packet)
            return
        except Exception as exc:  # 이 코덱이 없으면 다음 코덱으로
            last_error = exc
    raise RuntimeError(f"테스트 영상을 만들 수 없습니다: {last_error}")


def run_self_test(report_dir: Path) -> int:
    from PySide6 import __version__ as pyside_version
    from PySide6.QtWidgets import QApplication

    from . import __version__
    from .capture import ChangeDetector, ImageSaver, Region, crop, run_change_capture
    from .video_reader import VideoReader

    report_dir.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    failures = 0

    def check(name: str, ok: bool, detail: str = "") -> None:
        nonlocal failures
        failures += 0 if ok else 1
        lines.append(f"[{'PASS' if ok else 'FAIL'}] {name}{'  -  ' + detail if detail else ''}")

    app = QApplication.instance()
    lines += [
        f"app {__version__} / frozen={getattr(sys, 'frozen', False)}",
        f"python {platform.python_version()} on {platform.platform()}",
        f"PyAV {av.__version__} (libavcodec {'.'.join(map(str, getattr(av, 'library_versions', {}).get('libavcodec', ())))})",
        f"PySide6 {pyside_version} / Qt platform: {app.platformName()}",
        "",
    ]

    try:
        work = report_dir / "한글 폴더 테스트"
        video = work / "샘플 영상 1.mp4"
        make_sample_video(video)
        check("한글 경로에 테스트 영상 만들기", video.is_file(), str(video))

        with VideoReader(video) as reader:
            check("영상 열기 / 원본 해상도", (reader.width, reader.height) == (1280, 720),
                  f"{reader.width}x{reader.height}, {reader.fps:.3g}fps, {reader.duration:.2f}s")
            frame = reader.frame_at(2.5)
            check("정확한 시점 이동", abs(frame.time - 2.5) < 0.02, f"요청 2.5s -> {frame.time:.3f}s")
            color = frame.rgb()[100, 100]
            check("색 변환", np.abs(color.astype(int) - SEGMENT_COLORS[2]).max() < 25, f"RGB {tuple(int(c) for c in color)}")

            saver = ImageSaver(work / "저장 결과", video.stem, "PNG")
            path = saver.save(crop(frame.rgb(), Region(100, 50, 640, 360)), frame.time)
            from PIL import Image

            with Image.open(path) as im:
                size = im.size
            check("영역 잘라서 PNG 저장(한글 이름)", size == (640, 360), f"{path.name} {size}")

            saver.fmt = "JPG"
            jpg = saver.save(crop(frame.rgb(), None), frame.time)
            check("JPG 저장", jpg.is_file() and jpg.stat().st_size > 0, jpg.name)

        with VideoReader(video) as reader:
            saver = ImageSaver(work / "변화 감지", video.stem)
            n = run_change_capture(reader, Region(0, 0, 1280, 600), saver, 0, reader.duration, 0.25,
                                   ChangeDetector(5.0))
            check("화면 변화 감지", n == len(SEGMENT_COLORS), f"{n}장 저장 (기대 {len(SEGMENT_COLORS)}장)")

        # 실제 메인 창으로 '현재 장면 캡처'
        from .main_window import MainWindow

        window = MainWindow(ask_save_dir_on_start=False)
        window.save_dir = work / "창에서 캡처"
        window.resize(1280, 800)
        window.show()
        app.processEvents()
        opened = window.open_video(video)
        check("메인 창에서 영상 열기", opened)
        window.seek(1.5)
        window.view.set_selection(Region(200, 100, 800, 450), emit=True)
        window.capture_current()
        app.processEvents()
        saved = sorted(window.save_dir.glob("*.png"))
        check("메인 창에서 현재 장면 캡처", len(saved) == 1, saved[0].name if saved else "파일 없음")
        window.grab().save(str(report_dir / "screenshot.png"))
        window.close()
    except Exception:
        failures += 1
        lines.append("[FAIL] 예외 발생\n" + traceback.format_exc())

    lines += ["", f"RESULT: {'PASS' if failures == 0 else f'FAIL ({failures})'}"]
    (report_dir / "report.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0 if failures == 0 else 1
