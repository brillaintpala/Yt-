// Custom video player: transport controls, dual audio tracks, dual captions
// with styling, PiP, fullscreen, speed, resume, keyboard shortcuts.
import React, {
  useCallback, useEffect, useMemo, useRef, useState,
} from 'react';
import type { Segment, Settings } from '../api/client';
import { fmtDuration } from '../stores/appState';

export interface PlayerSources {
  video: string | null;
  originalAudio: string | null;
  dubbedAudio: string | null;
  originalSubs: Segment[] | null;
  translatedSubs: Segment[] | null;
}

interface Props {
  sources: PlayerSources;
  settings: Settings;
  onSavePosition?: (sec: number) => void;
  storageKey?: string;
}

type CaptionMode = 'off' | 'original' | 'translated' | 'dual';

const SPEEDS = [0.5, 0.75, 1, 1.25, 1.5, 1.75, 2];

export default function VideoPlayer({ sources, settings, onSavePosition, storageKey }: Props) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const dubRef = useRef<HTMLAudioElement>(null);
  const wrapRef = useRef<HTMLDivElement>(null);

  const [playing, setPlaying] = useState(false);
  const [time, setTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [volume, setVolume] = useState(1);
  const [muted, setMuted] = useState(false);
  const [speed, setSpeed] = useState<number>(
    typeof settings.playback_speed === 'number' ? settings.playback_speed : 1);
  const [fullscreen, setFullscreen] = useState(false);
  const [captionMode, setCaptionMode] = useState<CaptionMode>(() => {
    if (settings.dual_captions) return 'dual';
    if (settings.translated_captions && sources.translatedSubs) return 'translated';
    if (settings.original_captions && sources.originalSubs) return 'original';
    return 'off';
  });
  // which audible track: original video audio vs dubbed audio file
  const [audioTrack, setAudioTrack] = useState<'original' | 'dubbed'>('original');
  const [ready, setReady] = useState(false);

  // honor caption toggles from settings (independent of dubbing)
  useEffect(() => {
    if (!settings.original_captions && !settings.translated_captions) {
      setCaptionMode('off');
    } else if (settings.dual_captions && sources.originalSubs && sources.translatedSubs) {
      setCaptionMode('dual');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [settings.original_captions, settings.translated_captions, settings.dual_captions]);

  // If dubbed audio becomes available and toggle is on, prefer it
  useEffect(() => {
    if (sources.dubbedAudio && settings.dubbed_audio && !settings.original_audio) {
      setAudioTrack('dubbed');
    }
    if (!sources.dubbedAudio) setAudioTrack('original');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sources.dubbedAudio, settings.dubbed_audio, settings.original_audio]);

  // ---- resume playback position ----
  useEffect(() => {
    if (!settings.resume_playback || !storageKey || !ready) return;
    const raw = localStorage.getItem(`pos:${storageKey}`);
    if (raw) {
      const p = parseFloat(raw);
      if (p > 1 && videoRef.current) {
        videoRef.current.currentTime = p;
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, storageKey]);

  const persistPos = useCallback(() => {
    if (!settings.resume_playback || !storageKey) return;
    const v = videoRef.current;
    if (v && v.currentTime > 0) {
      localStorage.setItem(`pos:${storageKey}`, String(v.currentTime));
      onSavePosition?.(v.currentTime);
    }
  }, [settings.resume_playback, storageKey, onSavePosition]);

  // ---- keep dubbed audio in sync with video ----
  const syncDub = useCallback(() => {
    const v = videoRef.current;
    const d = dubRef.current;
    if (!v || !d) return;
    if (Math.abs(d.currentTime - v.currentTime) > 0.28) {
      d.currentTime = v.currentTime;
    }
    if (v.paused && !d.paused) d.pause();
    if (!v.paused && d.paused && audioTrack === 'dubbed') {
      void d.play().catch(() => undefined);
    }
  }, [audioTrack]);

  useEffect(() => {
    const v = videoRef.current;
    if (!v) return;
    const onTime = () => {
      setTime(v.currentTime);
      syncDub();
    };
    const onPlay = () => setPlaying(true);
    const onPause = () => { setPlaying(false); persistPos(); };
    const onEnd = () => { setPlaying(false); persistPos(); };
    const onMeta = () => {
      setDuration(v.duration || 0);
      setReady(true);
    };
    v.addEventListener('timeupdate', onTime);
    v.addEventListener('play', onPlay);
    v.addEventListener('pause', onPause);
    v.addEventListener('ended', onEnd);
    v.addEventListener('loadedmetadata', onMeta);
    return () => {
      v.removeEventListener('timeupdate', onTime);
      v.removeEventListener('play', onPlay);
      v.removeEventListener('pause', onPause);
      v.removeEventListener('ended', onEnd);
      v.removeEventListener('loadedmetadata', onMeta);
    };
  }, [syncDub, persistPos]);

  // volume/mute/speed propagation
  useEffect(() => {
    const v = videoRef.current;
    if (v) { v.volume = volume; v.muted = muted; v.playbackRate = speed; }
    const d = dubRef.current;
    if (d) { d.volume = volume; d.muted = muted || audioTrack !== 'dubbed';
             d.playbackRate = speed; }
  }, [volume, muted, speed, audioTrack]);

  // when switching audible track, mute the other side
  useEffect(() => {
    const v = videoRef.current;
    const d = dubRef.current;
    if (!v || !d) return;
    if (audioTrack === 'dubbed') {
      v.muted = true;
      d.muted = muted;
      if (!v.paused) void d.play().catch(() => undefined);
    } else {
      d.pause();
      d.muted = true;
      v.muted = muted;
    }
  }, [audioTrack, muted]);

  // ---- controls ----
  const togglePlay = useCallback(() => {
    const v = videoRef.current;
    if (!v) return;
    if (v.paused) void v.play();
    else v.pause();
  }, []);

  const seekBy = useCallback((delta: number) => {
    const v = videoRef.current;
    if (!v) return;
    v.currentTime = Math.max(0, Math.min(v.duration || 0, v.currentTime + delta));
    syncDub();
  }, [syncDub]);

  const seekTo = useCallback((t: number) => {
    const v = videoRef.current;
    if (!v) return;
    v.currentTime = t;
    setTime(t);
    syncDub();
  }, [syncDub]);

  const toggleFullscreen = useCallback(() => {
    const el = wrapRef.current;
    if (!el) return;
    if (document.fullscreenElement) void document.exitFullscreen();
    else void el.requestFullscreen();
  }, []);

  const togglePip = useCallback(async () => {
    const v = videoRef.current;
    if (!v) return;
    try {
      if (document.pictureInPictureElement) {
        await document.exitPictureInPicture();
      } else if (document.pictureInPictureEnabled) {
        await v.requestPictureInPicture();
      }
    } catch { /* PiP unsupported */ }
  }, []);

  const cycleCaptions = useCallback(() => {
    const hasO = !!sources.originalSubs;
    const hasT = !!sources.translatedSubs;
    setCaptionMode((m) => {
      if (m === 'off') return hasT ? 'translated' : hasO ? 'original' : 'off';
      if (m === 'original') return hasT ? 'translated' : 'off';
      if (m === 'translated') return hasO && hasT ? 'dual' : hasO ? 'original' : 'off';
      return 'off';
    });
  }, [sources.originalSubs, sources.translatedSubs]);

  // ---- keyboard shortcuts ----
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement;
      if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA'
        || target.tagName === 'SELECT' || target.isContentEditable)) return;
      switch (e.key) {
        case ' ': case 'k':
          e.preventDefault(); togglePlay(); break;
        case 'ArrowRight': e.preventDefault(); seekBy(10); break;
        case 'ArrowLeft': e.preventDefault(); seekBy(-10); break;
        case 'ArrowUp': e.preventDefault(); setVolume((v) => Math.min(1, v + 0.1)); break;
        case 'ArrowDown': e.preventDefault(); setVolume((v) => Math.max(0, v - 0.1)); break;
        case 'f': toggleFullscreen(); break;
        case 'p': void togglePip(); break;
        case 'm': setMuted((m) => !m); break;
        case 'c': cycleCaptions(); break;
        case 't':
          setCaptionMode((m) => (m === 'off' ? 'dual' : 'off'));
          break;
        case 'd':
          setAudioTrack((a) => (a === 'original' ? 'dubbed' : 'original'));
          break;
        case '>': case '.':
          setSpeed((s) => SPEEDS[Math.min(SPEEDS.length - 1, SPEEDS.indexOf(s) + 1)] ?? s);
          break;
        case '<': case ',':
          setSpeed((s) => SPEEDS[Math.max(0, SPEEDS.indexOf(s) - 1)] ?? s);
          break;
        case '0': case '1': case '2': case '3': case '4':
        case '5': case '6': case '7': case '8': case '9':
          if (duration > 0) seekTo((parseInt(e.key, 10) / 10) * duration);
          break;
        default: break;
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [togglePlay, seekBy, seekTo, toggleFullscreen, togglePip, cycleCaptions, duration]);

  useEffect(() => {
    const onFs = () => setFullscreen(!!document.fullscreenElement);
    document.addEventListener('fullscreenchange', onFs);
    return () => document.removeEventListener('fullscreenchange', onFs);
  }, []);

  // ---- active caption cues ----
  const offset = (settings.subtitle_timing_offset_ms ?? 0) / 1000;
  const cues = useMemo(() => {
    const t = time + offset;
    const pick = (segs: Segment[] | null) =>
      segs?.find((s) => t >= s.start && t <= s.end) ?? null;
    return {
      original: pick(sources.originalSubs),
      translated: pick(sources.translatedSubs),
    };
  }, [time, offset, sources.originalSubs, sources.translatedSubs]);

  const subStyle: React.CSSProperties = {
    fontFamily: String(settings.subtitle_font || 'inherit'),
    fontSize: `${settings.subtitle_font_size ?? 22}px`,
    color: String(settings.subtitle_text_color || '#fff'),
    backgroundColor: `rgba(0,0,0,${settings.subtitle_background_opacity ?? 0.65})`,
    maxWidth: `${settings.subtitle_max_width ?? 80}%`,
  };

  const showOriginal = (captionMode === 'original' || captionMode === 'dual')
    && !!cues.original && settings.original_captions;
  const showTranslated = (captionMode === 'translated' || captionMode === 'dual')
    && !!cues.translated && settings.translated_captions;

  const hasDub = !!sources.dubbedAudio && settings.dubbed_audio;
  const hasOrig = settings.original_audio;

  return (
    <div
      ref={wrapRef}
      style={{ display: 'flex', flexDirection: 'column', height: '100%',
               background: '#000', position: 'relative' }}
    >
      {/* video element */}
      {sources.video ? (
        <video
          ref={videoRef}
          src={sources.video}
          preload="metadata"
          crossOrigin="anonymous"
          onClick={togglePlay}
          style={{ flex: 1, minWidth: 0, minHeight: 0, width: '100%',
                   objectFit: 'contain', background: '#000' }}
        />
      ) : (
        <div style={{ flex: 1, display: 'grid', placeItems: 'center',
                      color: '#6b7280' }}>
          No video loaded — download or select a video first.
        </div>
      )}

      {/* separate dubbed-audio element (kept in sync) */}
      {hasDub && sources.dubbedAudio && (
        <audio ref={dubRef} src={sources.dubbedAudio} preload="auto" />
      )}

      {/* caption overlay */}
      <div className={`sub-overlay pos-${settings.subtitle_position || 'bottom'}`}>
        {showOriginal && cues.original && (
          <div className="sub-line" style={subStyle}>{cues.original.text}</div>
        )}
        {showTranslated && cues.translated && (
          <div
            className="sub-line secondary"
            style={{ ...subStyle, opacity: 0.92 }}
          >
            {cues.translated.text}
          </div>
        )}
      </div>

      {/* transport controls */}
      <div className="controls">
        <input
          type="range"
          className="scrubber"
          min={0}
          max={duration || 0}
          step={0.1}
          value={time}
          onChange={(e) => seekTo(parseFloat(e.target.value))}
          aria-label="Seek"
        />
        <div className="ctrl-row">
          <button className="ctrl-btn" onClick={togglePlay}
                  title="Play/Pause (Space)">
            {playing ? '⏸' : '▶'}
          </button>
          <button className="ctrl-btn" onClick={() => seekBy(-10)}
                  title="Back 10s (←)">⏪</button>
          <button className="ctrl-btn" onClick={() => seekBy(10)}
                  title="Forward 10s (→)">⏩</button>
          <span className="time">
            {fmtDuration(time)} / {fmtDuration(duration)}
          </span>

          <button
            className={`ctrl-btn ${muted || volume === 0 ? '' : 'on'}`}
            onClick={() => setMuted((m) => !m)}
            title="Mute (M)"
          >
            {muted || volume === 0 ? '🔇' : '🔊'}
          </button>
          <input
            type="range" className="scrubber vol-slider" min={0} max={1} step={0.05}
            value={muted ? 0 : volume}
            onChange={(e) => { setVolume(parseFloat(e.target.value)); setMuted(false); }}
            aria-label="Volume"
          />

          <span className="grow" />

          {/* audio track: original vs dubbed */}
          {hasDub && (
            <>
              <button
                className={`ctrl-btn ${audioTrack === 'original' ? 'on' : ''}`}
                onClick={() => setAudioTrack('original')}
                disabled={!hasOrig}
                title="Original audio (D)"
              >ORG</button>
              <button
                className={`ctrl-btn ${audioTrack === 'dubbed' ? 'on' : ''}`}
                onClick={() => setAudioTrack('dubbed')}
                title="Dubbed audio (D)"
              >DUB</button>
            </>
          )}

          {/* captions */}
          <button
            className={`ctrl-btn ${captionMode !== 'off' ? 'on' : ''}`}
            onClick={cycleCaptions}
            title="Captions cycle: off → translated → dual (C / T)"
          >
            {captionMode === 'dual' ? 'CC⊕' : captionMode === 'off' ? 'CC' : 'CC●'}
          </button>

          {/* speed */}
          <select
            className="speed-select"
            value={speed}
            onChange={(e) => setSpeed(parseFloat(e.target.value))}
            title="Playback speed (, / .)"
            aria-label="Playback speed"
          >
            {SPEEDS.map((s) => (
              <option key={s} value={s}>{s}×</option>
            ))}
          </select>

          <button className="ctrl-btn" onClick={() => void togglePip()}
                  title="Picture-in-picture (P)">⧉</button>
          <button className="ctrl-btn" onClick={toggleFullscreen}
                  title="Fullscreen (F)">
            {fullscreen ? '⛶' : '⛶'}
          </button>
        </div>
      </div>
    </div>
  );
}
