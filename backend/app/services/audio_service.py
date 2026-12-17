"""Audio service: FFmpeg extraction, mixing, time-stretch and sync utilities."""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from ..config import TMP_DIR

_FFMPEG_EXE: str | None = None


class AudioError(RuntimeError):
    pass


def ffmpeg_exe() -> str:
    """Locate ffmpeg: PATH first, then the bundled imageio-ffmpeg binary."""
    global _FFMPEG_EXE
    if _FFMPEG_EXE:
        return _FFMPEG_EXE
    found = shutil.which("ffmpeg")
    if found:
        _FFMPEG_EXE = found
        return found
    try:
        import imageio_ffmpeg
        _FFMPEG_EXE = imageio_ffmpeg.get_ffmpeg_exe()
        return _FFMPEG_EXE
    except Exception as e:
        raise AudioError(f"ffmpeg not available: {e}")


def probe(path: str | Path) -> dict[str, Any]:
    """Probe media with ffmpeg (no ffprobe needed): duration + streams."""
    ff = ffmpeg_exe()
    cmd = [ff, "-hide_banner", "-i", str(path), "-f", "null", "-"]
    # `ffmpeg -i` prints stream info to stderr before failing without output
    proc = subprocess.run([ff, "-hide_banner", "-i", str(path)],
                          capture_output=True, text=True, timeout=60)
    err = proc.stderr
    info: dict[str, Any] = {"duration": None, "has_video": False,
                            "has_audio": False, "raw": err[-4000:]}
    for line in err.splitlines():
        line = line.strip()
        if line.startswith("Duration:"):
            # Duration: 00:00:03.30, start: 0.000000, bitrate: 123 kb/s
            try:
                ts = line.split("Duration:")[1].split(",")[0].strip()
                h, m, s = ts.split(":")
                info["duration"] = int(h) * 3600 + int(m) * 60 + float(s)
            except (ValueError, IndexError):
                pass
        elif "Video:" in line and info["has_video"] is False:
            if "Unsupported" not in line and "Video:" in line.split(",")[0]:
                info["has_video"] = True
        elif "Audio:" in line:
            info["has_audio"] = True
    return info


def run_ffmpeg(args: list[str], timeout: int = 600) -> subprocess.CompletedProcess:
    ff = ffmpeg_exe()
    cmd = [ff, "-hide_banner", "-nostdin", "-y", *args]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise AudioError(f"ffmpeg failed ({proc.returncode}): "
                         f"{proc.stderr[-800:]}")
    return proc


def extract_audio(video: str | Path, out_wav: str | Path,
                  sample_rate: int = 16000, mono: bool = True) -> Path:
    """Extract a 16-bit PCM WAV track for AI processing."""
    out_wav = Path(out_wav)
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    args = ["-i", str(video), "-vn"]
    if mono:
        args += ["-ac", "1"]
    args += ["-ar", str(sample_rate), "-c:a", "pcm_s16le", str(out_wav)]
    run_ffmpeg(args)
    if not out_wav.exists() or out_wav.stat().st_size == 0:
        raise AudioError("Audio extraction produced no output")
    return out_wav


def extract_original_audio(video: str | Path, out_path: str | Path) -> Path:
    """Full-quality original audio track (m4a/mp3) kept as a separate file."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    suffix = out_path.suffix.lower()
    if suffix == ".mp3":
        args = ["-i", str(video), "-vn", "-c:a", "libmp3lame", "-q:a", "2",
                str(out_path)]
    elif suffix == ".wav":
        args = ["-i", str(video), "-vn", "-c:a", "pcm_s16le", str(out_path)]
    else:  # m4a / default
        args = ["-i", str(video), "-vn", "-c:a", "aac", "-b:a", "192k",
                str(out_path)]
    run_ffmpeg(args)
    return out_path


def wav_duration(path: str | Path) -> float:
    import wave
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / float(w.getframerate())


def time_stretch(input_wav: str | Path, output_wav: str | Path,
                 factor: float, max_factor: float = 1.5) -> Path:
    """Change speech rate with atempo (factor>1 = faster). Clamped."""
    factor = max(1.0 / max_factor, min(factor, max_factor))
    if abs(factor - 1.0) < 0.02:
        if Path(input_wav) != Path(output_wav):
            shutil.copyfile(input_wav, output_wav)
        return Path(output_wav)
    run_ffmpeg(["-i", str(input_wav), "-filter:a", f"atempo={factor:.4f}",
                str(output_wav)])
    return Path(output_wav)


def mix_tracks(base_wav: str | Path, overlay_wav: str | Path,
               out_wav: str | Path, overlay_gain: float = 1.0,
               base_gain: float = 1.0) -> Path:
    """Mix two WAVs (same sample rate expected; padded to the longer one)."""
    run_ffmpeg([
        "-i", str(base_wav), "-i", str(overlay_wav),
        "-filter_complex",
        f"[0:a]volume={base_gain}[a];[1:a]volume={overlay_gain}[b];"
        f"[a][b]amix=inputs=2:duration=longest:normalize=0[out]",
        "-map", "[out]", "-c:a", "pcm_s16le", str(out_wav),
    ])
    return Path(out_wav)


def duck_audio(original_wav: str | Path, speech_wav: str | Path,
               out_wav: str | Path, duck_gain: float = 0.25) -> Path:
    """Duck the original audio under the dubbed speech track.

    speech_wav is a timeline-aligned speech-only track; wherever it has
    signal, the original is attenuated (background music/SFX preserved).
    """
    run_ffmpeg([
        "-i", str(original_wav), "-i", str(speech_wav),
        "-filter_complex",
        (
            "[1:a]asplit=2[sp][spref];"
            # speech track triggers gain reduction on the original wherever
            # dubbed speech is present; BGM/SFX stay audible in the gaps
            "[0:a][spref]sidechaincompress=threshold=0.015:ratio=12:"
            "attack=15:release=350[ducked];"
            "[ducked][sp]amix=inputs=2:duration=longest:normalize=0[out]"
        ),
        "-map", "[out]", "-c:a", "pcm_s16le", str(out_wav),
    ])
    return Path(out_wav)


def place_segments(segments: list[dict[str, Any]], clip_dir: str | Path,
                   total_duration: float, sample_rate: int = 16000,
                   gap_padding: float = 0.05,
                   progress_cb: Any = None) -> Path:
    """Build the dubbed speech timeline from per-segment TTS clips.

    Each clip is placed at its original segment start time; overlaps are
    prevented by trimming a clip to the next segment's start (or fading out).
    Returns a mono 16 kHz WAV of `total_duration` seconds.
    """
    import array
    clip_dir = Path(clip_dir)
    n_total = int(total_duration * sample_rate)
    timeline = array.array("h", bytes(2 * n_total))

    # Load clips and compute placements
    prepared: list[tuple[float, array.array]] = []
    for i, seg in enumerate(segments):
        clip_path = clip_dir / f"seg_{i:04d}.wav"
        if not clip_path.exists():
            continue
        data = _read_wav_mono(clip_path, sample_rate)
        if data is None or len(data) == 0:
            continue
        prepared.append((float(seg["start"]), data))
        if progress_cb:
            progress_cb(i + 1, len(segments))

    prepared.sort(key=lambda x: x[0])
    for idx, (start, data) in enumerate(prepared):
        start_n = int(start * sample_rate)
        # cap length by next segment start to avoid overlap
        if idx + 1 < len(prepared):
            limit_n = int(prepared[idx + 1][0] * sample_rate) - start_n
        else:
            limit_n = n_total - start_n
        usable = data[:max(0, limit_n)]
        end_n = min(start_n + len(usable), n_total)
        if start_n >= n_total:
            continue
        for j in range(end_n - start_n):
            timeline[start_n + j] = usable[j]

    out = clip_dir.parent / "dubbed_speech_timeline.wav"
    _write_wav_mono(out, timeline, sample_rate)
    return out


def _read_wav_mono(path: Path, target_rate: int) -> array.array | None:
    import array as arr
    try:
        import wave
        with wave.open(str(path), "rb") as w:
            rate = w.getframerate()
            ch = w.getnchannels()
            width = w.getsampwidth()
            raw = w.readframes(w.getnframes())
    except Exception:
        return None
    if width != 2:
        return None
    samples = arr.array("h")
    samples.frombytes(raw)
    if ch > 1:
        mono = arr.array("h")
        for i in range(0, len(samples) - ch + 1, ch):
            mono.append(sum(samples[i:i + ch]) // ch)
        samples = mono
    if rate != target_rate:
        # linear resample (adequate for speech placement)
        ratio = rate / target_rate
        out_len = int(len(samples) / ratio)
        out = arr.array("h")
        for i in range(out_len):
            pos = i * ratio
            j = int(pos)
            frac = pos - j
            if j + 1 < len(samples):
                v = int(samples[j] * (1 - frac) + samples[j + 1] * frac)
            else:
                v = samples[j] if j < len(samples) else 0
            out.append(max(-32768, min(32767, v)))
        samples = out
    return samples


def _write_wav_mono(path: Path, samples: array.array, rate: int) -> None:
    import wave
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(samples.tobytes())


def save_segments_wav(segments: list[dict], texts_clip_dir: Path,
                      out_path: Path) -> Path:
    """(Re)build timeline — alias used by the pipeline."""
    total = max((s["end"] for s in segments), default=0)
    return place_segments(segments, texts_clip_dir, total)
