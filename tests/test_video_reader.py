import numpy as np
import pytest

from conftest import encode_video, numbered_frame, read_number
from videocapture.video_reader import VideoOpenError, VideoReader

FPS = 25


def test_basic_info(numbered_video):
    with VideoReader(numbered_video) as r:
        assert (r.width, r.height) == (320, 240)
        assert r.fps == pytest.approx(FPS)
        assert r.duration == pytest.approx(160 / FPS, abs=0.05)


def test_sequential_read_returns_every_frame(numbered_video):
    with VideoReader(numbered_video) as r:
        numbers = []
        while (f := r.read_next()) is not None:
            numbers.append(read_number(f.rgb()))
            assert f.time == pytest.approx(numbers[-1] / FPS, abs=1e-3)
        assert numbers == list(range(160))


@pytest.mark.parametrize("index", [0, 1, 11, 12, 13, 50, 99, 100, 131, 159])
def test_frame_at_is_exact(numbered_video, index):
    with VideoReader(numbered_video) as r:
        f = r.frame_at(index / FPS)
        assert read_number(f.rgb()) == index
        # 프레임 사이 시각이면 그 시각에 보이는 (앞) 프레임
        f = r.frame_at(index / FPS + 0.5 / FPS)
        assert read_number(f.rgb()) == index


def test_random_access_and_forward_mix(numbered_video):
    with VideoReader(numbered_video) as r:
        for index in [80, 81, 85, 140, 20, 21, 159, 3, 120, 119, 118]:
            assert read_number(r.frame_at(index / FPS).rgb()) == index
        # frame_at 뒤의 read_next는 바로 다음 프레임
        r.frame_at(40 / FPS)
        assert read_number(r.read_next().rgb()) == 41


def test_beyond_end_and_back(numbered_video):
    with VideoReader(numbered_video) as r:
        assert read_number(r.frame_at(999).rgb()) == 159
        assert r.read_next() is None
        assert read_number(r.frame_at(10 / FPS).rgb()) == 10


def test_fast_seek_lands_on_keyframe(numbered_video):
    with VideoReader(numbered_video) as r:
        n = read_number(r.frame_at(30 / FPS, exact=False).rgb())
        assert n <= 30 and n % 12 == 0


def test_rotation_metadata_is_applied(tmp_path):
    path = encode_video(tmp_path / "rot.mp4", (numbered_frame(i) for i in range(10)), rotation=90)
    with VideoReader(path) as r:
        assert (r.width, r.height) == (240, 320)
        img = r.read_next().rgb()
        assert img.shape == (320, 240, 3)
        # 반시계 90도 회전: 원래 왼쪽 위(빨강)가 왼쪽 아래로 간다.
        assert img[-40, 40, 0] > 180 and img[-40, 40, 1] < 90
        assert img[40, 40, 0] < 120


def test_full_resolution_preserved(tmp_path):
    frames = [np.zeros((1080, 1920, 3), np.uint8) for _ in range(3)]
    path = encode_video(tmp_path / "fhd.mp4", frames)
    with VideoReader(path) as r:
        assert r.read_next().rgb().shape == (1080, 1920, 3)


def test_not_a_video(tmp_path):
    bad = tmp_path / "가짜.mp4"
    bad.write_bytes(b"this is not a video")
    with pytest.raises(VideoOpenError):
        VideoReader(bad)
