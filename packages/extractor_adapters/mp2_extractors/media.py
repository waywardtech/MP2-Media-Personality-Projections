"""Deterministic media extraction adapters.

These functions are pure with respect to MP2 state: they take a local path plus an
ExtractorSpec and return JSON-serialisable measurements. Persistence, lineage and
retry semantics belong to the orchestrator.
"""

from __future__ import annotations

import hashlib
import json
import math
import subprocess
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .registry import (
    FFMPEG_MEZZANINE,
    FFMPEG_NORMALIZE_AUDIO,
    FFPROBE,
    LIBROSA_AUDIO,
    OPENCV_VISUAL,
    PYSCENEDETECT,
    TEXT_STATISTICS,
    ExtractorSpec,
)


def _seconds(timecode: Any) -> float:
    """Seconds from a PySceneDetect timecode across 0.6/0.7 API versions."""
    value = getattr(timecode, "seconds", None)
    if value is not None:
        return float(value)
    return float(timecode.get_seconds())


def _finite(value: Any) -> Any:
    """Replace NaN/inf so measurements stay valid JSON for PostgreSQL."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, list):
        return [_finite(item) for item in value]
    if isinstance(value, dict):
        return {key: _finite(item) for key, item in value.items()}
    return value


# --- ffprobe ------------------------------------------------------------------------------

def probe_media(path: Path, spec: ExtractorSpec = FFPROBE) -> dict[str, Any]:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    )
    return json.loads(result.stdout)


def probe_summary(probe: dict[str, Any]) -> dict[str, Any]:
    """Stable, provider-neutral summary of an ffprobe document."""
    fmt = probe.get("format", {})
    video = next((s for s in probe.get("streams", []) if s.get("codec_type") == "video"), {})
    audio = next((s for s in probe.get("streams", []) if s.get("codec_type") == "audio"), {})
    duration = fmt.get("duration")
    return _finite({
        "duration_s": float(duration) if duration is not None else None,
        "container": fmt.get("format_name"),
        "size_bytes": int(fmt["size"]) if fmt.get("size") else None,
        "video_codec": video.get("codec_name"),
        "width": video.get("width"),
        "height": video.get("height"),
        "frame_rate": video.get("avg_frame_rate"),
        "audio_codec": audio.get("codec_name"),
        "sample_rate": int(audio["sample_rate"]) if audio.get("sample_rate") else None,
        "channels": audio.get("channels"),
    })


# --- normalization ------------------------------------------------------------------------


@contextmanager
def _atomic_output(target: Path) -> Iterator[Path]:
    """A killed or failed encoder must never leave a cache hit at the final path."""
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.stem}.{uuid.uuid4().hex}.partial{target.suffix}")
    try:
        yield temporary
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise RuntimeError("encoder produced no output")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)

def normalize_audio(source: Path, target: Path,
                    spec: ExtractorSpec = FFMPEG_NORMALIZE_AUDIO) -> dict[str, Any]:
    """Extract a deterministic mono PCM track used by every audio extractor and by ASR."""
    rate = int(spec.parameters["sample_rate"])
    channels = int(spec.parameters["channels"])
    with _atomic_output(target) as temporary:
        subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-i", str(source),
             "-vn", "-ac", str(channels), "-ar", str(rate), "-c:a", spec.parameters["codec"],
             str(temporary)],
            check=True, capture_output=True, text=True,
        )
    return {"sample_rate": rate, "channels": channels, "bytes": target.stat().st_size}


def has_audio_stream(probe: dict[str, Any]) -> bool:
    return any(s.get("codec_type") == "audio" for s in probe.get("streams", []))


# --- shot segmentation --------------------------------------------------------------------

def detect_shots(path: Path, spec: ExtractorSpec = PYSCENEDETECT) -> list[dict[str, Any]]:
    """Return shot boundaries as millisecond ranges with transition candidates."""
    from scenedetect import ContentDetector, SceneManager, open_video

    video = open_video(str(path))
    manager = SceneManager()
    manager.add_detector(ContentDetector(
        threshold=float(spec.parameters["threshold"]),
        min_scene_len=int(spec.parameters["min_scene_len"]),
    ))
    manager.detect_scenes(video, show_progress=False)
    scenes = manager.get_scene_list()

    if not scenes:
        # A single uninterrupted shot is a valid result, not a failure.
        duration_s = _seconds(video.duration) if video.duration else 0.0
        return [{"index": 0, "start_ms": 0, "end_ms": int(round(duration_s * 1000)),
                 "transition_candidate": "none"}]

    shots: list[dict[str, Any]] = []
    for index, (start, end) in enumerate(scenes):
        shots.append({
            "index": index,
            "start_ms": int(round(_seconds(start) * 1000)),
            "end_ms": int(round(_seconds(end) * 1000)),
            # PySceneDetect ContentDetector reports cuts; dissolves are not distinguished.
            "transition_candidate": "cut" if index > 0 else "none",
        })
    return shots


# --- visual measures ----------------------------------------------------------------------

def visual_measures(path: Path, start_ms: int, end_ms: int,
                    spec: ExtractorSpec = OPENCV_VISUAL) -> dict[str, Any]:
    """Sample frames across a segment and reduce them to visual measurements."""
    import cv2
    import numpy as np

    samples = max(1, int(spec.parameters["frames_per_segment"]))
    hue_bins = int(spec.parameters["hue_bins"])
    capture = cv2.VideoCapture(str(path))
    if not capture.isOpened():
        raise RuntimeError(f"OpenCV could not open {path}")
    try:
        span = max(end_ms - start_ms, 1)
        # Deterministic sample positions strictly inside the segment.
        offsets = [start_ms + span * (i + 1) / (samples + 1) for i in range(samples)]
        frames = []
        for offset in offsets:
            capture.set(cv2.CAP_PROP_POS_MSEC, float(offset))
            ok, frame = capture.read()
            if ok and frame is not None:
                frames.append(frame)
        if not frames:
            raise RuntimeError("OpenCV returned no frames for the requested segment")

        lum_means, lum_vars, sat_means, edge_densities, histograms = [], [], [], [], []
        for frame in frames:
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
            lum_means.append(float(gray.mean()))
            lum_vars.append(float(gray.var()))
            sat_means.append(float(hsv[:, :, 1].mean()))
            edge_densities.append(float((cv2.Canny(gray,
                int(spec.parameters["canny_low"]), int(spec.parameters["canny_high"])) > 0).mean()))
            hist = np.histogram(hsv[:, :, 0], bins=hue_bins, range=(0, 180), density=True)[0]
            histograms.append(hist)

        # Frame difference and motion magnitude need consecutive frames.
        frame_diff, motion_magnitude = None, None
        if len(frames) > 1:
            grays = [cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) for f in frames]
            diffs = [float(np.abs(grays[i + 1].astype(np.int16)
                                  - grays[i].astype(np.int16)).mean())
                     for i in range(len(grays) - 1)]
            frame_diff = float(np.mean(diffs))
            flows = []
            for i in range(len(grays) - 1):
                flow = cv2.calcOpticalFlowFarneback(grays[i], grays[i + 1], None,
                                                    0.5, 3, 15, 3, 5, 1.2, 0)
                flows.append(float(np.linalg.norm(flow, axis=2).mean()))
            motion_magnitude = float(np.mean(flows))

        return _finite({
            "frames_sampled": len(frames),
            "luminance_mean": float(np.mean(lum_means)),
            "luminance_variance": float(np.mean(lum_vars)),
            "saturation_mean": float(np.mean(sat_means)),
            "edge_density": float(np.mean(edge_densities)),
            "spatial_density_proxy": float(np.mean(edge_densities)),
            "hue_histogram": [float(x) for x in np.mean(histograms, axis=0)],
            "frame_difference_mean": frame_diff,
            "motion_magnitude_mean": motion_magnitude,
        })
    finally:
        capture.release()


# --- audio measures -----------------------------------------------------------------------

def audio_measures(wav_path: Path, start_ms: int | None = None, end_ms: int | None = None,
                   spec: ExtractorSpec = LIBROSA_AUDIO) -> dict[str, Any]:
    import librosa
    import numpy as np

    offset = (start_ms or 0) / 1000.0
    duration = None if end_ms is None else max((end_ms - (start_ms or 0)) / 1000.0, 0.0)
    samples, sample_rate = librosa.load(str(wav_path), sr=None, mono=True,
                                        offset=offset, duration=duration)
    if samples.size == 0:
        return {"samples": 0}

    threshold = float(spec.parameters["silence_rms_threshold"])
    rms = librosa.feature.rms(y=samples)[0]
    centroid = librosa.feature.spectral_centroid(y=samples, sr=sample_rate)[0]
    bandwidth = librosa.feature.spectral_bandwidth(y=samples, sr=sample_rate)[0]
    rolloff = librosa.feature.spectral_rolloff(y=samples, sr=sample_rate)[0]
    mfcc = librosa.feature.mfcc(y=samples, sr=sample_rate, n_mfcc=int(spec.parameters["n_mfcc"]))
    chroma = librosa.feature.chroma_stft(y=samples, sr=sample_rate)
    onset = librosa.onset.onset_strength(y=samples, sr=sample_rate)
    tempo = librosa.beat.beat_track(y=samples, sr=sample_rate)[0]

    silent = rms < threshold
    # Longest consecutive run of silent frames, reported in frames and seconds.
    longest_run, run = 0, 0
    for value in silent:
        run = run + 1 if value else 0
        longest_run = max(longest_run, run)
    hop_s = 512 / sample_rate
    peak = float(np.max(np.abs(samples)))

    return _finite({
        "samples": int(samples.size),
        "sample_rate": int(sample_rate),
        "duration_s": float(samples.size / sample_rate),
        "rms_mean": float(rms.mean()),
        "rms_max": float(rms.max()),
        "energy_mean": float(np.mean(samples.astype(np.float64) ** 2)),
        "silence_ratio": float(silent.mean()),
        "longest_silence_run_s": float(longest_run * hop_s),
        "spectral_centroid_mean": float(centroid.mean()),
        "spectral_bandwidth_mean": float(bandwidth.mean()),
        "spectral_rolloff_mean": float(rolloff.mean()),
        "mfcc_mean": [float(x) for x in mfcc.mean(axis=1)],
        "chroma_mean": [float(x) for x in chroma.mean(axis=1)],
        "onset_strength_mean": float(onset.mean()),
        "tempo_candidate": float(np.asarray(tempo).reshape(-1)[0]),
        "peak_amplitude": peak,
        "dynamic_range_proxy": float(peak - rms.mean()),
    })


# --- dialogue statistics ------------------------------------------------------------------

def dialogue_statistics(utterances: list[dict[str, Any]], span_s: float,
                        spec: ExtractorSpec = TEXT_STATISTICS) -> dict[str, Any]:
    """Utterance-level statistics. No speaker identity is derived or stored."""
    words = sum(len(str(u.get("text", "")).split()) for u in utterances)
    spoken_s = sum(max(float(u.get("end_s", 0)) - float(u.get("start_s", 0)), 0.0)
                   for u in utterances)
    return _finite({
        "utterance_count": len(utterances),
        "word_count": words,
        "words_per_minute": (words / span_s * 60.0) if span_s > 0 else None,
        "dialogue_density": (spoken_s / span_s) if span_s > 0 else None,
        "mean_utterance_words": (words / len(utterances)) if utterances else 0.0,
        "spoken_duration_s": spoken_s,
    })

# --- analysis mezzanine ---------------------------------------------------------------------

def build_mezzanine(source: Path, target: Path,
                    spec: ExtractorSpec = FFMPEG_MEZZANINE) -> dict[str, Any]:
    """Transcode to a progressive, uniformly-decodable copy for visual analysis.

    This exists because OpenCV cannot decode every format MP2 will be handed. An
    interlaced NTSC DV master (`yuv411p`) makes OpenCV's swscaler return a constant frame
    while still reporting success - silently producing meaningless measurements. ffmpeg
    decodes the same file correctly, so the pipeline normalizes through ffmpeg first and
    lets OpenCV read something it is guaranteed to handle.

    The mezzanine is a disposable intermediate. The master stays canonical in mp2-raw, and
    resolution is preserved so visual measurements still describe the work rather than a
    downscale of it.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    args = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-i", str(source),
        # yadif deinterlaces; format= forces progressive 4:2:0, which every decoder handles.
        "-vf", f"yadif=0:-1:0,format={spec.parameters['pixel_format']}",
        "-c:v", spec.parameters["codec"],
        "-preset", spec.parameters["preset"],
        "-crf", str(spec.parameters["crf"]),
        # Audio is analysed from the normalized PCM track, so the mezzanine carries none.
        "-an",
        str(target),
    ]
    with _atomic_output(target) as temporary:
        args[-1] = str(temporary)
        subprocess.run(args, check=True, capture_output=True, text=True)
    return {
        "codec": spec.parameters["codec"],
        "pixel_format": spec.parameters["pixel_format"],
        "crf": spec.parameters["crf"],
        "bytes": target.stat().st_size,
    }


def _frame_signature(frame: Any) -> str:
    """Small, decode-sensitive signature of a frame.

    Downsampling first means two genuinely similar frames of real footage still differ,
    while a decoder emitting the same buffer repeatedly collapses to one value.
    """
    import cv2

    small = cv2.resize(frame, (16, 16), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    return hashlib.sha256(gray.tobytes()).hexdigest()[:16]


def probe_decodability(path: Path, samples: int = 8) -> dict[str, Any]:
    """Reject failed decoding, without mistaking genuine static footage for failure.

    Constant OpenCV output is suspicious, not proof of failure. For that case compare
    bounded 16x16 BGR samples against FFmpeg's decoder. A static title card is legitimate;
    a constant OpenCV buffer that disagrees with the independent decoder is not.
    """
    import cv2
    import numpy as np

    if samples < 1:
        raise ValueError("samples must be positive")
    capture = cv2.VideoCapture(str(path))
    if not capture.isOpened():
        return {"opened": False, "frames_sampled": 0, "distinct_frames": 0,
                "decodable": False, "reason": "decoder could not open the file"}
    try:
        duration_ms = 0.0
        fps = capture.get(cv2.CAP_PROP_FPS) or 0.0
        count = capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0
        if fps > 0 and count > 0:
            duration_ms = (count / fps) * 1000.0

        requested = min(samples, max(1, int(count))) if count > 0 else samples
        signatures: list[str] = []
        thumbnails: list[tuple[float, Any]] = []
        for index in range(requested):
            offset_ms = 0.0
            if duration_ms > 0:
                # Land on a frame timestamp, not beyond the final frame of a tiny clip.
                offset_ms = int(count * (index + 0.5) / requested) / fps * 1000
                capture.set(cv2.CAP_PROP_POS_MSEC, offset_ms)
            ok, frame = capture.read()
            if ok and frame is not None:
                signatures.append(_frame_signature(frame))
                thumbnails.append((offset_ms, cv2.resize(
                    frame, (16, 16), interpolation=cv2.INTER_AREA)))

        distinct = len(set(signatures))
        decodable = len(signatures) == requested
        reason = "" if decodable else "decoder failed to return all requested samples"
        reference_checked = False
        if decodable and distinct == 1:
            reference_checked = True
            for offset_ms, thumbnail in thumbnails:
                try:
                    result = subprocess.run(
                        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
                         "-ss", str(offset_ms / 1000), "-i", str(path),
                         "-frames:v", "1", "-vf", "scale=16:16:flags=area",
                         "-pix_fmt", "bgr24", "-f", "rawvideo", "pipe:1"],
                        check=True, capture_output=True, timeout=30,
                    )
                    if len(result.stdout) != 16 * 16 * 3:
                        raise ValueError("reference decoder returned no complete frame")
                    reference = np.frombuffer(result.stdout, dtype=np.uint8).reshape(16, 16, 3)
                    # Allow scaler/color-rounding differences; reject a stale/blank buffer.
                    error = np.abs(reference.astype(np.int16) - thumbnail.astype(np.int16))
                    if float(error.mean()) > 12:
                        decodable = False
                        reason = "constant OpenCV output disagrees with FFmpeg reference samples"
                        break
                except (OSError, subprocess.SubprocessError, ValueError):
                    decodable = False
                    reason = "could not verify constant output with the reference decoder"
                    break
        return {"opened": True, "frames_sampled": len(signatures),
                "distinct_frames": distinct, "decodable": decodable, "reason": reason,
                "reference_checked": reference_checked}
    finally:
        capture.release()
