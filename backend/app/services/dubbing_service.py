"""Dubbing pipeline: video → audio → transcription → translation → TTS →
synchronization → final tracks.

Each stage is resumable (outputs cached on disk, skipped when present),
progress is reported through the jobs table, and every feature toggle from
settings is honored independently — turning captions off never disables
dubbing, and vice versa.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from ..config import MEDIA_DIR, TMP_DIR, load_settings
from ..db import execute, one, query
from . import audio_service, subtitle_service, translation_service, tts_service
from .transcription_service import (TranscriptionError, load_transcript,
                                    save_transcript, transcribe)

ProgressFn = Callable[[float, str], None]


class DubbingError(RuntimeError):
    pass


# Stage weights for overall progress reporting
STAGES = [
    ("extract", "Extracting audio", 0.08),
    ("transcribe", "Transcribing speech", 0.30),
    ("translate", "Translating segments", 0.22),
    ("tts", "Generating dubbed speech", 0.25),
    ("sync", "Synchronizing & mixing", 0.10),
    ("subtitles", "Writing subtitles", 0.05),
]


def _stage_progress(job_id: str, stage_index: int, frac: float, msg: str) -> None:
    base = sum(w for _, _, w in STAGES[:stage_index])
    weight = STAGES[stage_index][2]
    overall = min(base + weight * max(0.0, min(frac, 1.0)), 0.999)
    execute("UPDATE jobs SET progress=?, message=?, updated_at=? WHERE id=?",
            (overall, msg, time.time(), job_id))


def start_dubbing(library_id: str, target_language: str,
                  source_language: str | None = None) -> str:
    job_id = uuid.uuid4().hex[:16]
    payload = {"library_id": library_id, "target": target_language,
               "source": source_language}
    execute(
        "INSERT INTO jobs(id, type, library_id, state, progress, message,"
        " payload_json, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (job_id, "dubbing", library_id, "queued", 0.0, "Queued",
         json.dumps(payload), time.time(), time.time()))
    execute("UPDATE library SET dubbing_status='queued', updated_at=? WHERE id=?",
            (time.time(), library_id))
    threading.Thread(target=_run_pipeline, args=(job_id,), daemon=True).start()
    return job_id


def _library_dir(library_id: str) -> Path:
    d = MEDIA_DIR / library_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def _run_pipeline(job_id: str) -> None:
    row = one("SELECT payload_json, library_id FROM jobs WHERE id=?", (job_id,))
    if not row:
        return
    payload = json.loads(row["payload_json"] or "{}")
    lib_id = payload["library_id"]
    settings = load_settings()

    def set_state(state: str, msg: str, error: str | None = None) -> None:
        execute("UPDATE jobs SET state=?, message=?, error=?, updated_at=?"
                " WHERE id=?", (state, msg, error, time.time(), job_id))
        if state in ("done", "error"):
            execute("UPDATE library SET dubbing_status=?, updated_at=? WHERE id=?",
                    ("done" if state == "done" else "error", time.time(), lib_id))

    set_state("running", "Starting pipeline…")
    try:
        result = run_pipeline(lib_id, payload.get("source"),
                              payload["target"],
                              progress=lambda f, m: _stage_progress(
                                  job_id, _current_stage[0], f, m))
        set_state("done", "Dubbing complete")
        execute("UPDATE jobs SET payload_json=? WHERE id=?",
                (json.dumps({**payload, "result": result}), job_id))
    except (DubbingError, TranscriptionError) as e:
        set_state("error", str(e), error=str(e))
    except Exception as e:  # noqa: BLE001
        msg = f"{type(e).__name__}: {e}"
        set_state("error", msg, error=msg)


_current_stage = [0]


def _download_for_pipeline(library_id: str, url: str,
                           progress: ProgressFn | None = None) -> str | None:
    """Synchronously download the source video for a dubbing job.

    Reuses the download service's job machinery so pause/cancel and the
    downloads page keep working; returns the final file path or None.
    """
    from . import download_service

    job_id = download_service.create_job(
        "download", library_id,
        {"url": url, "quality": load_settings().get("download_quality", "best"),
         "dest_subdir": library_id})
    download_service.control_flags(job_id)

    # mirror download progress into the dubbing job while it runs
    stop_poll = threading.Event()
    last = {"p": -1.0}

    def _poll() -> None:
        while not stop_poll.is_set():
            row = one("SELECT state, progress, message FROM jobs WHERE id=?",
                      (job_id,))
            if row and progress and row["progress"] != last["p"]:
                last["p"] = row["progress"]
                progress(float(row["progress"]), row["message"] or "Downloading")
            if row and row["state"] in ("done", "error", "canceled"):
                return
            time.sleep(0.4)

    poller = threading.Thread(target=_poll, daemon=True)
    poller.start()
    try:
        # runs synchronously in this thread; writes its own job row
        download_service._run_download(job_id)
    finally:
        stop_poll.set()
        poller.join(timeout=2)

    row = one("SELECT state, payload_json FROM jobs WHERE id=?", (job_id,))
    if not row or row["state"] != "done":
        return None
    payload = json.loads(row["payload_json"] or "{}")
    path = payload.get("result_path")
    if path and Path(path).exists():
        size = Path(path).stat().st_size
        execute("INSERT OR REPLACE INTO files(id, library_id, kind, path, size,"
                " created_at) VALUES (?,?,?,?,?,?)",
                (f"{library_id}:video", library_id, "video", path, size,
                 time.time()))
        execute("UPDATE library SET video_path=?, download_status='done',"
                " updated_at=? WHERE id=?",
                (path, time.time(), library_id))
        return path
    return None


def run_pipeline(library_id: str, source_lang: str | None, target_lang: str,
                 progress: ProgressFn | None = None) -> dict[str, Any]:
    """Execute the full dubbing pipeline for a library item (resumable)."""
    settings = load_settings()
    lib = one("SELECT * FROM library WHERE id=?", (library_id,))
    if not lib:
        raise DubbingError(f"Library item not found: {library_id}")

    def stage(i: int, frac: float, msg: str) -> None:
        _current_stage[0] = i
        if progress:
            progress(frac, msg)

    video_path = lib["video_path"]
    if not video_path or not Path(video_path).exists():
        # fall back to any video file registered on this library row
        row = one("SELECT path FROM files WHERE library_id=? AND kind='video'",
                  (library_id,))
        video_path = row["path"] if row else None
    if not video_path or not Path(video_path).exists():
        # no local file yet — fetch it first (progress → same job),
        # but only when the auto_download toggle allows it
        source_url = lib["source_url"]
        if not source_url:
            raise DubbingError(
                "Video file missing and no source URL — download the video first")
        if not settings.get("auto_download", True):
            raise DubbingError(
                "Video not downloaded yet and Auto download is off — "
                "enable it in Settings → Downloads & playback, or download "
                "the video first from the Downloads page.")
        stage(0, 0.0, "Downloading video…")
        downloaded = _download_for_pipeline(library_id, source_url,
                                            lambda f, m: stage(0, f * 0.5,
                                                               f"Downloading: {m}"))
        if not downloaded:
            raise DubbingError(
                "Video download failed — check the URL and network, then retry")
        video_path = downloaded

    out_dir = _library_dir(library_id)
    work = out_dir / "work"
    work.mkdir(exist_ok=True)

    # ---------------------------------------------------------------- stage 0
    stage(0, 0.0, "Extracting audio…")
    original_wav = work / "original_16k.wav"
    original_full = out_dir / "original_audio.mp3"
    if not original_wav.exists():
        audio_service.extract_audio(video_path, original_wav)
    if settings.get("original_audio") and not original_full.exists():
        try:
            audio_service.extract_original_audio(video_path, original_full)
        except audio_service.AudioError:
            pass  # original track export is best-effort
    duration = audio_service.wav_duration(original_wav)
    stage(0, 1.0, "Audio extracted")

    # ---------------------------------------------------------------- stage 1
    segments_src: list[dict] | None = None
    detected_lang = source_lang
    if settings.get("auto_transcription"):
        stage(1, 0.0, "Transcribing…")
        cached = load_transcript(library_id, "original")
        if cached:
            segments_src = cached
            stage(1, 1.0, "Using cached transcript")
        else:
            t = transcribe(
                original_wav,
                language=source_lang if not settings.get("auto_language_detection")
                or source_lang else None,
                provider=settings.get("transcription_provider", "auto"),
                model=settings.get("nvidia_transcription_model", "auto"),
                progress=lambda f, m: stage(1, f, m),
            )
            segments_src = t["segments"]
            detected_lang = t.get("language") or source_lang
            save_transcript(library_id, "original", segments_src)
            if settings.get("save_transcript"):
                subtitle_service.save_subtitles(
                    segments_src, out_dir / "transcript_original.srt")
                (out_dir / "transcript_original.json").write_text(
                    json.dumps(segments_src, ensure_ascii=False, indent=1),
                    encoding="utf-8")
    if not segments_src:
        # Transcription disabled: fall back to provided source transcript if any
        segments_src = load_transcript(library_id, "original") or []
    if not segments_src:
        if not settings.get("auto_transcription"):
            raise DubbingError(
                "Automatic transcription is off and no source transcript exists. "
                "Enable Auto transcription or import a transcript first.")
        raise DubbingError("No speech detected / transcript is empty")

    detected_lang = detected_lang or source_lang or "en"

    # ---------------------------------------------------------------- stage 2
    segments_dst: list[dict] = []
    if settings.get("auto_translation") and target_lang != detected_lang:
        stage(2, 0.0, "Translating…")
        cached_t = load_transcript(library_id, "translated")
        cache_valid = (cached_t and len(cached_t) == len(segments_src)
                       and all(s.get("source_text") == o.get("text")
                               for s, o in zip(cached_t, segments_src)))
        if cache_valid:
            segments_dst = cached_t
            stage(2, 1.0, "Using cached translation")
        else:
            segments_dst = translation_service.translate_segments(
                segments_src, detected_lang, target_lang,
                provider=settings.get("translation_provider", "auto"),
                model=settings.get("nvidia_translation_model", "auto"),
                progress=lambda f, m: stage(2, f, m))
            save_transcript(library_id, "translated", segments_dst)
    else:
        segments_dst = [dict(s, source_text=s.get("text", ""))
                        for s in segments_src]

    # ---------------------------------------------------------------- stage 3
    dubbed_timeline = None
    if settings.get("ai_voice_generation") and settings.get("dubbed_audio"):
        stage(3, 0.0, "Generating speech…")
        clips_dir = work / "clips"
        clips_dir.mkdir(exist_ok=True)
        total = len(segments_dst)
        done_clips = 0
        for i, seg in enumerate(segments_dst):
            clip = clips_dir / f"seg_{i:04d}.wav"
            if clip.exists() and clip.stat().st_size > 44:
                done_clips += 1
                continue
            text = (seg.get("text") or "").strip()
            if not text:
                # empty translation → silence placeholder (write tiny silence)
                _write_silence(clip, 0.3)
                done_clips += 1
                continue
            speed = 1.0
            seg_dur = max(seg["end"] - seg["start"], 0.2)
            tts_service.synthesize_segment(
                text, clip, language=target_lang,
                provider=settings.get("tts_provider", "auto"),
                model=settings.get("nvidia_tts_model", "auto"),
                speed=speed,
                progress=None)
            # If speech is much longer than its slot, speed it up to fit
            try:
                clip_dur = audio_service.wav_duration(clip)
                if clip_dur > seg_dur * 1.35 and seg_dur > 0.4:
                    factor = min(clip_dur / seg_dur, 1.5)
                    audio_service.time_stretch(clip, clip.with_suffix(".fit.wav"),
                                               factor)
                    clip.with_suffix(".fit.wav").replace(clip)
            except audio_service.AudioError:
                pass
            done_clips += 1
            stage(3, done_clips / max(total, 1),
                  f"Synthesized {done_clips}/{total}")

        # Respect feature toggles: dubbed audio may be generated but muted
        if settings.get("dubbed_audio"):
            stage(3, 1.0, "Building speech timeline")
            dubbed_timeline = audio_service.place_segments(
                segments_dst, clips_dir, duration,
                progress_cb=lambda i, n: stage(3, 0.9 + 0.1 * i / max(n, 1),
                                               f"Placed {i}/{n}"))
    # ---------------------------------------------------------------- stage 4
    stage(4, 0.0, "Mixing tracks…")
    # save_dubbed_audio: persist the track as a library asset (out_dir,
    # registered in files) or keep it session-only in work/.
    keep_dubbed = bool(settings.get("save_dubbed_audio", True))
    dubbed_full = (out_dir if keep_dubbed else work) / "dubbed_audio.mp3"
    if dubbed_timeline is not None and settings.get("dubbed_audio"):
        if settings.get("background_preservation") and settings.get("original_audio"):
            # keep BGM/SFX: duck original under dubbed speech
            mixed_wav = work / "dubbed_mixed.wav"
            try:
                audio_service.duck_audio(original_wav, dubbed_timeline, mixed_wav)
            except audio_service.AudioError:
                audio_service.mix_tracks(original_wav, dubbed_timeline,
                                         mixed_wav, overlay_gain=1.0,
                                         base_gain=0.3)
        else:
            mixed_wav = work / "dubbed_mixed.wav"
            audio_service.mix_tracks(dubbed_timeline, dubbed_timeline,
                                     mixed_wav, overlay_gain=1.0, base_gain=0.0)
            # overlay onto silence — actually just copy speech timeline
            import shutil as _sh
            _sh.copyfile(dubbed_timeline, mixed_wav)
        # Export as mp3 (kept separate from original track)
        try:
            audio_service.run_ffmpeg([
                "-i", str(mixed_wav), "-c:a", "libmp3lame", "-q:a", "2",
                str(dubbed_full)])
        except audio_service.AudioError:
            dubbed_full = mixed_wav
        # Also keep the pure speech-only track
        import shutil as _sh
        _sh.copyfile(dubbed_timeline,
                     (out_dir if keep_dubbed else work) / "dubbed_speech.wav")
    stage(4, 1.0, "Tracks mixed")

    # ---------------------------------------------------------------- stage 5
    stage(5, 0.0, "Writing subtitles…")
    # Auto subtitle sync: retime translated cues to the actual synthesized
    # speech (clip durations) instead of the source segment boundaries.
    if (settings.get("auto_subtitle_sync")
            and settings.get("ai_voice_generation")
            and settings.get("dubbed_audio")):
        clips_dir = work / "clips"
        if clips_dir.is_dir():
            for i, seg in enumerate(segments_dst):
                clip = clips_dir / f"seg_{i:04d}.wav"
                if not clip.exists():
                    continue
                try:
                    clip_dur = audio_service.wav_duration(clip)
                except audio_service.AudioError:
                    continue
                new_end = seg["start"] + max(clip_dur, 0.25)
                # never overlap the next cue
                if i + 1 < len(segments_dst):
                    new_end = min(new_end, segments_dst[i + 1]["start"] - 0.05)
                seg["end"] = round(min(new_end, duration), 3)
            # persist the retimed cues so the side-by-side transcript view
            # matches the exported SRT/VTT
            save_transcript(library_id, "translated", segments_dst)
            stage(5, 0.3, "Subtitle timing synced to speech")
    offset = int(settings.get("subtitle_timing_offset_ms", 0))
    results: dict[str, Any] = {"library_id": library_id,
                               "source_language": detected_lang,
                               "target_language": target_lang}
    if settings.get("save_transcript") and segments_src:
        subtitle_service.save_subtitles(
            segments_src, out_dir / "transcript_original.srt", "srt", offset)
        subtitle_service.save_subtitles(
            segments_src, out_dir / "transcript_original.vtt", "vtt", offset)
        results["subtitle_original"] = str(out_dir / "transcript_original.srt")
    if settings.get("save_translated_subtitles") and segments_dst:
        subtitle_service.save_subtitles(
            segments_dst, out_dir / "transcript_translated.srt", "srt", offset)
        subtitle_service.save_subtitles(
            segments_dst, out_dir / "transcript_translated.vtt", "vtt", offset)
        results["subtitle_translated"] = str(out_dir / "transcript_translated.srt")
    stage(5, 1.0, "Subtitles written")

    # Register generated files in the library (deletable individually)
    def add_file(kind: str, path: Path) -> None:
        if path.exists():
            execute(
                "INSERT OR REPLACE INTO files(id, library_id, kind, path, size,"
                " created_at) VALUES (?,?,?,?,?,?)",
                (f"{library_id}:{kind}", library_id, kind, str(path),
                 path.stat().st_size, time.time()))

    add_file("original_audio", out_dir / "original_audio.mp3")
    if keep_dubbed:
        # session-only tracks (save_dubbed_audio off) live in work/ and are
        # never registered as library assets
        add_file("dubbed_audio", out_dir / "dubbed_audio.mp3")
    else:
        execute("DELETE FROM files WHERE library_id=? AND kind='dubbed_audio'",
                (library_id,))
    add_file("subtitle_src", out_dir / "transcript_original.srt")
    add_file("subtitle_dst", out_dir / "transcript_translated.srt")

    execute("UPDATE library SET dubbing_status='done', source_language=?,"
            " target_language=?, updated_at=? WHERE id=?",
            (detected_lang, target_lang, time.time(), library_id))

    results.update({
        "segments_original": len(segments_src),
        "segments_translated": len(segments_dst),
        "dubbed_audio": str(dubbed_full) if dubbed_full.exists() else None,
        "original_audio": str(original_full) if original_full.exists() else None,
        "duration": duration,
    })
    return results


def _write_silence(path: Path, seconds: float) -> None:
    import array
    rate = 16000
    samples = array.array("h", bytes(2 * int(rate * seconds)))
    audio_service._write_wav_mono(path, samples, rate)
