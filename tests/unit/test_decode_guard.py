"""The decode guard, and why it exists.

An interlaced NTSC DV master made OpenCV return the *same constant frame* for every read
while reporting `ok=True`. Nothing raised. The pipeline produced two "shots" for an
85-minute film and identical visual measurements for both — numbers that were structurally
perfect, fully lineage-tracked, and completely meaningless.

A silent wrong answer is worse than a loud failure, so decodability is now checked
explicitly and the run fails rather than recording measurements that cannot be trusted.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from mp2_extractors import FFMPEG_MEZZANINE, probe_decodability

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")

requires_ffmpeg = pytest.mark.skipif(
    __import__("shutil").which("ffmpeg") is None,
    reason="ffmpeg not available outside the MP2 image",
)


def _write_video(path: Path, frames: list, fps: int = 10) -> Path:
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps,
                             (frames[0].shape[1], frames[0].shape[0]))
    for frame in frames:
        writer.write(frame)
    writer.release()
    return path


def _varying(count: int = 60) -> list:
    """Frames whose content genuinely changes, like real footage."""
    out = []
    for i in range(count):
        frame = np.zeros((64, 64, 3), dtype=np.uint8)
        # A moving block plus a ramp, so both structure and brightness vary.
        x = (i * 3) % 48
        frame[10:30, x:x + 12] = 255
        frame[:, :, 2] = (i * 4) % 256
        out.append(frame)
    return out


def _constant(count: int = 60) -> list:
    """Frames that never change — what a broken decoder emits."""
    frame = np.full((64, 64, 3), 37, dtype=np.uint8)
    return [frame.copy() for _ in range(count)]


@requires_ffmpeg
def test_real_footage_is_reported_decodable(tmp_path: Path) -> None:
    path = _write_video(tmp_path / "varying.mp4", _varying())
    result = probe_decodability(path, samples=8)

    assert result["opened"] is True
    assert result["decodable"] is True
    assert result["distinct_frames"] > 1
    assert result["reason"] == ""


@requires_ffmpeg
def test_a_genuine_constant_stream_is_decodable(tmp_path: Path) -> None:
    """Static title cards are valid media; constant output alone proves nothing."""
    path = _write_video(tmp_path / "constant.mp4", _constant())
    result = probe_decodability(path, samples=8)

    assert result["frames_sampled"] > 1
    assert result["distinct_frames"] == 1
    assert result["decodable"] is True
    assert result["reference_checked"] is True


@requires_ffmpeg
def test_a_silent_constant_decoder_is_rejected(tmp_path, monkeypatch):
    path = _write_video(tmp_path / "varying.mp4", _varying())
    real_capture = cv2.VideoCapture

    class StuckCapture:
        def __init__(self, path):
            self.capture = real_capture(path)

        def __getattr__(self, name):
            return getattr(self.capture, name)

        def read(self):
            return True, np.full((64, 64, 3), 37, dtype=np.uint8)

    monkeypatch.setattr(cv2, "VideoCapture", StuckCapture)
    result = probe_decodability(path)
    assert result["decodable"] is False
    assert result["reference_checked"] is True
    assert "disagrees" in result["reason"]


@pytest.mark.parametrize("operation", ["build_mezzanine", "normalize_audio"])
def test_failed_encoder_does_not_publish_a_partial_or_replace_a_good_file(
    tmp_path, monkeypatch, operation
):
    from mp2_extractors import media

    target = tmp_path / ("target.mp4" if operation == "build_mezzanine" else "target.wav")

    def fail(args, **kwargs):
        Path(args[-1]).write_bytes(b"truncated")
        raise subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(media.subprocess, "run", fail)
    for existing in [None, b"previous valid result"]:
        if existing is not None:
            target.write_bytes(existing)
        with pytest.raises(subprocess.CalledProcessError):
            getattr(media, operation)(tmp_path / "source.mov", target)
        assert target.read_bytes() == existing if existing else not target.exists()
        assert not list(tmp_path.glob("*.partial*"))


def test_an_unopenable_file_is_reported_not_merely_empty(tmp_path: Path) -> None:
    path = tmp_path / "not-a-video.mp4"
    path.write_bytes(b"this is not media")
    result = probe_decodability(path, samples=4)

    assert result["decodable"] is False
    assert result["opened"] is False or result["frames_sampled"] == 0


def test_mezzanine_spec_targets_a_universally_decodable_format() -> None:
    params = FFMPEG_MEZZANINE.parameters
    # Progressive 4:2:0 is the point: interlaced 4:1:1 is what OpenCV could not convert.
    assert params["pixel_format"] == "yuv420p"
    assert params["deinterlace"] == "yadif"
    assert FFMPEG_MEZZANINE.repeatability_class == "D0"
    assert FFMPEG_MEZZANINE.license_record != "unrecorded"


@requires_ffmpeg
def test_mezzanine_round_trip_is_decodable(tmp_path: Path) -> None:
    """Build a mezzanine from real input and confirm the guard passes on the output."""
    from mp2_extractors import build_mezzanine

    source = tmp_path / "source.mp4"
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", "testsrc2=size=160x120:rate=10:duration=3",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source)],
        check=True, capture_output=True,
    )

    target = tmp_path / "mezzanine.mp4"
    info = build_mezzanine(source, target, FFMPEG_MEZZANINE)

    assert target.is_file() and info["bytes"] > 0
    assert info["pixel_format"] == "yuv420p"
    assert probe_decodability(target, samples=6)["decodable"] is True
