"""테스트용 동영상을 즉석에서 만들어 주는 도우미."""

from __future__ import annotations

import fractions
import sys
from pathlib import Path

import av
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

BITS = 10
BLOCK = 24


def encode_video(path: Path, frames, fps: int = 25, gop: int = 12, codec: str = "libx264", rotation: int = 0):
    """frames: RGB numpy 배열을 내는 이터러블."""
    with av.open(str(path), "w") as out:
        stream = None
        for img in frames:
            if stream is None:
                h, w = img.shape[:2]
                stream = out.add_stream(codec, rate=fps)
                stream.width, stream.height = w, h
                stream.pix_fmt = "yuv420p"
                stream.codec_context.gop_size = gop
                stream.options = {"crf": "18", "bf": "2"}
                stream.time_base = fractions.Fraction(1, fps * 512)
            frame = av.VideoFrame.from_ndarray(img, format="rgb24")
            for packet in stream.encode(frame):
                out.mux(packet)
        for packet in stream.encode():
            out.mux(packet)
    if rotation:
        import shutil
        import subprocess

        if shutil.which("ffmpeg") is None:
            pytest.skip("회전 메타데이터를 넣으려면 ffmpeg가 필요합니다")

        tmp = path.with_name("rot_" + path.name)
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-display_rotation", str(rotation), "-i", str(path), "-c", "copy", str(tmp)],
            check=True,
        )
        tmp.replace(path)
    return path


def numbered_frame(i: int, w: int = 320, h: int = 240) -> np.ndarray:
    """프레임 번호를 흑백 블록(2진수)으로 새긴 이미지."""
    img = np.full((h, w, 3), 60, np.uint8)
    img[: h // 2, : w // 2] = (220, 40, 40)  # 왼쪽 위는 빨간색 (회전 확인용)
    for b in range(BITS):
        if (i >> b) & 1:
            img[h - BLOCK * 2 : h - BLOCK, b * BLOCK + 4 : (b + 1) * BLOCK, :] = 255
        else:
            img[h - BLOCK * 2 : h - BLOCK, b * BLOCK + 4 : (b + 1) * BLOCK, :] = 0
    return img


def read_number(rgb: np.ndarray) -> int:
    h = rgb.shape[0]
    row = rgb[h - BLOCK * 2 + 4 : h - BLOCK - 4]
    n = 0
    for b in range(BITS):
        if row[:, b * BLOCK + 8 : (b + 1) * BLOCK - 4].mean() > 128:
            n |= 1 << b
    return n


@pytest.fixture(scope="session")
def numbered_video(tmp_path_factory) -> Path:
    """25fps, 160프레임(6.4초), 키프레임 12프레임마다. 경로에 한글 포함."""
    folder = tmp_path_factory.mktemp("영상 폴더")
    return encode_video(folder / "테스트 영상.mp4", (numbered_frame(i) for i in range(160)))


@pytest.fixture(scope="session")
def slides_video(tmp_path_factory) -> Path:
    """2초마다 바뀌는 '슬라이드' 5장 + 0.4초 페이드 전환 + 작게 움직이는 커서."""
    folder = tmp_path_factory.mktemp("slides")
    fps, per_slide, fade = 25, 50, 10
    rng = np.random.default_rng(1)
    slides = [rng.integers(0, 255, (12, 16, 3)).astype(np.uint8).repeat(20, 0).repeat(20, 1) for _ in range(5)]

    def frames():
        for i in range(per_slide * 5):
            idx, pos = divmod(i, per_slide)
            img = slides[idx].astype(np.float32)
            if idx > 0 and pos < fade:  # 이전 슬라이드에서 페이드
                a = pos / fade
                img = slides[idx - 1] * (1 - a) + img * a
            img = img.astype(np.uint8)
            cx = (i * 3) % 300  # 움직이는 작은 커서
            img[100:108, cx : cx + 6] = 255
            yield img

    return encode_video(folder / "slides.mp4", frames(), fps=fps, gop=25)
