import numpy as np
import pytest
from PIL import Image

from conftest import read_number
from videocapture.capture import (
    ChangeDetector,
    ImageSaver,
    Region,
    crop,
    run_change_capture,
    run_interval_capture,
    safe_stem,
    sample_times,
    timestamp_label,
)
from videocapture.video_reader import VideoReader


def test_region_clamp_and_crop():
    img = np.arange(10 * 20 * 3, dtype=np.uint8).reshape(10, 20, 3)
    assert crop(img, Region(2, 3, 5, 4)).shape == (4, 5, 3)
    assert np.array_equal(crop(img, Region(2, 3, 5, 4)), img[3:7, 2:7])
    assert Region(15, 8, 10, 10).clamped(20, 10) == Region(15, 8, 5, 2)
    assert Region(30, 0, 5, 5).clamped(20, 10) is None
    assert crop(img, None) is img


def test_names():
    assert timestamp_label(3723.5) == "01-02-03-500"
    assert timestamp_label(0) == "00-00-00-000"
    assert safe_stem('강의: 1/2*?') == "강의_ 1_2__"
    assert safe_stem("...") == "capture"


def test_sample_times():
    assert sample_times(0, 10, 2.5) == [0, 2.5, 5, 7.5, 10]
    assert sample_times(1, 1.9, 1) == [1]
    assert sample_times(5, 1, 1) == []


def test_saver_formats_and_unique_names(tmp_path):
    img = np.zeros((50, 80, 3), np.uint8)
    img[:, :40] = (255, 0, 0)
    saver = ImageSaver(tmp_path / "한글 폴더", "강의 영상", "PNG")
    p1 = saver.save(img, 12.345)
    p2 = saver.save(img, 12.345)
    assert p1.name == "강의 영상_00-00-12-345.png"
    assert p2.name == "강의 영상_00-00-12-345 (2).png"
    assert np.array_equal(np.asarray(Image.open(p1)), img)  # PNG는 무손실
    saver.fmt = "JPG"
    p3 = saver.save(img, 1)
    assert p3.suffix == ".jpg" and Image.open(p3).size == (80, 50)


def test_interval_capture(numbered_video, tmp_path):
    saver = ImageSaver(tmp_path, "v")
    progress = []
    with VideoReader(numbered_video) as r:
        n = run_interval_capture(r, Region(0, 0, 320, 240), saver, 0.0, 6.0, 1.0,
                                 on_progress=lambda f, p: progress.append(f))
    files = sorted(tmp_path.glob("*.png"))
    assert n == 7 and len(files) == 7
    assert [read_number(np.asarray(Image.open(f))) for f in files] == [0, 25, 50, 75, 100, 125, 150]
    assert progress[-1] == 1.0


def test_interval_capture_crops_region(numbered_video, tmp_path):
    saver = ImageSaver(tmp_path, "v")
    with VideoReader(numbered_video) as r:
        run_interval_capture(r, Region(10, 20, 100, 50), saver, 2.0, 3.0, 0.5)
    files = sorted(tmp_path.glob("*.png"))
    assert len(files) == 3
    assert all(Image.open(f).size == (100, 50) for f in files)
    assert files[0].name == "v_00-00-02-000.png"


def test_interval_shorter_than_frame_skips_duplicates(numbered_video, tmp_path):
    saver = ImageSaver(tmp_path, "v")
    with VideoReader(numbered_video) as r:
        n = run_interval_capture(r, None, saver, 0.0, 0.2, 0.01)
    assert n == 6  # 0.0~0.2초에 들어 있는 프레임 0..5


def test_interval_stop(numbered_video, tmp_path):
    saver = ImageSaver(tmp_path, "v")
    calls = []
    with VideoReader(numbered_video) as r:
        n = run_interval_capture(r, None, saver, 0, 6, 0.5, should_stop=lambda: len(calls) >= 3,
                                 on_progress=lambda f, p: calls.append(p))
    assert n == 3


@pytest.mark.parametrize("stable", [True, False])
def test_change_detection_finds_each_slide(slides_video, tmp_path, stable):
    saver = ImageSaver(tmp_path, "s")
    det = ChangeDetector(threshold_percent=5.0, wait_until_stable=stable)
    with VideoReader(slides_video) as r:
        n = run_change_capture(r, None, saver, 0.0, r.duration, 0.2, det)
        times = [float(f.stem.split("_")[1].split("-")[2]) + int(f.stem.split("-")[-1]) / 1000
                 for f in sorted(tmp_path.glob("*.png"))]
    if stable:
        assert n == 5, times
        # 페이드(각 슬라이드 시작 후 0.4초)가 끝난 뒤의 장면이어야 한다.
        for i, t in enumerate(times[1:], start=1):
            assert 2 * i + 0.4 <= t < 2 * i + 1.5
    else:
        # 안정화 대기를 끄면 전환 효과 중간 장면도 저장된다 (기본값을 켬으로 둔 이유).
        assert n > 5, times


def test_change_detection_ignores_small_motion(slides_video, tmp_path):
    # 슬라이드 하나 구간(0.5~1.9초)에서는 커서만 움직이므로 첫 장면 1장만 저장
    saver = ImageSaver(tmp_path, "s")
    with VideoReader(slides_video) as r:
        n = run_change_capture(r, None, saver, 0.5, 1.9, 0.1, ChangeDetector(5.0))
    assert n == 1


def test_change_detection_region_only(slides_video, tmp_path):
    # 커서가 지나가는 줄만 지정하면 작은 영역에서는 커서가 큰 변화가 된다.
    saver = ImageSaver(tmp_path, "s")
    with VideoReader(slides_video) as r:
        n = run_change_capture(r, Region(0, 96, 40, 16), saver, 0.5, 1.9, 0.1,
                               ChangeDetector(5.0, wait_until_stable=False))
    assert n >= 2
    assert Image.open(next(tmp_path.glob("*.png"))).size == (40, 16)
