// Dub studio: player + side-by-side transcripts + pipeline status +
// audio-track controls + caption settings.
import { useCallback, useEffect, useMemo, useState } from 'react';
import { api } from '../api/client';
import type { Job, LibraryItem, Segment } from '../api/client';
import VideoPlayer from '../components/VideoPlayer';
import {
  fmtDuration, pushToast, useJobs, useSettings,
} from '../stores/appState';

const LANGUAGES = [
  ['en', 'English'], ['es', 'Spanish'], ['fr', 'French'], ['de', 'German'],
  ['it', 'Italian'], ['pt', 'Portuguese'], ['ru', 'Russian'], ['zh', 'Chinese'],
  ['ja', 'Japanese'], ['ko', 'Korean'], ['hi', 'Hindi'], ['ar', 'Arabic'],
  ['tr', 'Turkish'], ['nl', 'Dutch'],
] as const;

const STAGES = [
  ['extract', 'Extracting audio'],
  ['transcribe', 'Transcription'],
  ['translate', 'Translation'],
  ['tts', 'Voice generation'],
  ['sync', 'Synchronization'],
  ['subtitles', 'Subtitles'],
] as const;

interface Props {
  libraryId?: string;
  url?: string;
}

export default function Dub({ libraryId, url }: Props) {
  const { settings, update } = useSettings();
  const { map: jobMap } = useJobs();
  const [item, setItem] = useState<LibraryItem | null>(null);
  const [origSegs, setOrigSegs] = useState<Segment[]>([]);
  const [transSegs, setTransSegs] = useState<Segment[]>([]);
  const [target, setTarget] = useState('es');
  const [tab, setTab] = useState<'status' | 'original' | 'translated' | 'caption'>('status');
  const [editing, setEditing] = useState<{ kind: string; idx: number } | null>(null);
  const [busy, setBusy] = useState(false);
  const [dubJob, setDubJob] = useState<Job | null>(null);

  const load = useCallback(async () => {
    if (!libraryId) return;
    try {
      const it = await api.getLibraryItem(libraryId);
      setItem(it);
      setOrigSegs(it.transcript_original || []);
      setTransSegs(it.transcript_translated || []);
      if (it.target_language) setTarget(it.target_language);
    } catch (e) {
      pushToast((e as Error).message, 'error');
    }
  }, [libraryId]);

  useEffect(() => { void load(); }, [load]);

  // track the dubbing job for this library item
  useEffect(() => {
    if (!libraryId) return;
    const jobs = Object.values(jobMap) as Job[];
    const found = jobs.find(
      (j) => j.type === 'dubbing' && j.library_id === libraryId
        && (j.state === 'running' || j.state === 'queued' || j.state === 'done'
            || j.state === 'error'));
    if (found) setDubJob(found);
  }, [jobMap, libraryId]);

  // refresh item when dubbing completes
  useEffect(() => {
    if (dubJob?.state === 'done') void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dubJob?.state]);

  const startDub = async () => {
    if (!libraryId && !url) return;
    setBusy(true);
    try {
      const res = await api.startDubbing({
        library_id: libraryId,
        url: libraryId ? undefined : url,
        target_language: target,
      });
      setDubJob({
        id: res.job_id, type: 'dubbing', library_id: res.library_id,
        state: 'queued', progress: 0, message: 'Queued', speed: 0, eta: 0,
        total_bytes: 0, downloaded_bytes: 0, error: null, payload: {},
      });
      pushToast('Dubbing started', 'success');
      if (!libraryId) {
        // newly created — reload once backend registers it
        setTimeout(() => { window.location.hash = ''; void load(); }, 800);
      }
    } catch (e) {
      pushToast((e as Error).message, 'error');
    } finally {
      setBusy(false);
    }
  };

  const saveSegments = async (kind: 'original' | 'translated',
                              segs: Segment[]) => {
    if (!libraryId) return;
    try {
      await api.putTranscript(libraryId, kind, segs);
      pushToast(`${kind === 'original' ? 'Source' : 'Translated'} transcript saved`,
                'success');
    } catch (e) {
      pushToast((e as Error).message, 'error');
    }
  };

  const downloadAudio = async (kind: 'dubbed_audio' | 'original_audio') => {
    if (!item) return;
    const p = item.audio_urls[kind];
    if (!p) { pushToast('Track not generated yet', 'error'); return; }
    const a = document.createElement('a');
    a.href = p;
    a.download = `${item.title || 'audio'}-${kind}.mp3`;
    a.click();
  };

  const exportSubs = async (kind: 'original' | 'translated',
                            format: 'srt' | 'vtt') => {
    const segs = kind === 'original' ? origSegs : transSegs;
    if (!segs.length) { pushToast('No transcript to export', 'error'); return; }
    try {
      const { content } = await api.renderSubtitles(
        format, segs, settings?.subtitle_timing_offset_ms ?? 0);
      const blob = new Blob([content], { type: 'text/plain;charset=utf-8' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = `transcript_${kind}.${format}`;
      a.click();
      URL.revokeObjectURL(a.href);
    } catch (e) {
      pushToast((e as Error).message, 'error');
    }
  };

  const sources = useMemo(() => ({
    video: item?.video_url ?? null,
    originalAudio: item?.audio_urls?.original_audio ?? null,
    dubbedAudio: item?.audio_urls?.dubbed_audio ?? null,
    originalSubs: origSegs.length ? origSegs : null,
    translatedSubs: transSegs.length ? transSegs : null,
  }), [item, origSegs, transSegs]);

  const stageState = (idx: number): 'done' | 'active' | 'error' | 'pending' => {
    if (!dubJob) return 'pending';
    const p = dubJob.progress;
    const bounds: Array<[number, number]> = [
      [0, 0.08], [0.08, 0.38], [0.38, 0.60], [0.60, 0.85], [0.85, 0.95], [0.95, 1.01],
    ];
    const [lo, hi] = bounds[idx];
    if (dubJob.state === 'done') return 'done';
    if (dubJob.state === 'error') {
      return p >= lo ? 'error' : 'pending';
    }
    if (p >= hi) return 'done';
    if (p >= lo) return 'active';
    return 'pending';
  };

  if (!libraryId && !url) {
    return (
      <div className="empty">
        <div className="big">🎬</div>
        <p>Select a video from the Library or paste a URL on Home.</p>
      </div>
    );
  }

  return (
    <div className="player-page">
      {/* ---------------- player column ---------------- */}
      <div className="player-col">
        {sources.video ? (
          <VideoPlayer
            sources={sources}
            settings={settings!}
            storageKey={libraryId || url}
          />
        ) : (
          <div style={{
            flex: 1, display: 'flex', flexDirection: 'column',
            alignItems: 'center', justifyContent: 'center', gap: 14,
            color: 'var(--text-dim)', background: 'var(--bg-elev)',
          }}>
            <div style={{ fontSize: 40 }}>📭</div>
            <div>{item ? 'Video file missing — download it first'
                      : 'Loading…'}</div>
            {item && item.source_url && (
              <button className="btn primary"
                      onClick={async () => {
                        try {
                          await api.startDownload(item.source_url!, {
                            library_id: item.id,
                          });
                          pushToast('Download started', 'success');
                        } catch (e) {
                          pushToast((e as Error).message, 'error');
                        }
                      }}>
                Download video
              </button>
            )}
          </div>
        )}
      </div>

      {/* ---------------- side panel ---------------- */}
      <div className="side-col">
        <div style={{ padding: '13px 14px 0' }}>
          <div className="flex-between" style={{ marginBottom: 10 }}>
            <div style={{
              fontWeight: 650, fontSize: 14, overflow: 'hidden',
              textOverflow: 'ellipsis', whiteSpace: 'nowrap',
            }}>
              {item?.title || (url ? 'New dubbing' : '–')}
            </div>
            <span className={`badge ${
              item?.dubbing_status === 'done' ? 'green'
              : dubJob?.state === 'running' ? 'amber'
              : dubJob?.state === 'error' ? 'red' : ''}`}
            >
              {item?.dubbing_status === 'done' ? 'dubbed'
               : dubJob?.state === 'running' ? `${Math.round((dubJob.progress || 0) * 100)}%`
               : dubJob?.state === 'error' ? 'error'
               : dubJob ? dubJob.state : 'idle'}
            </span>
          </div>

          {/* start bar */}
          <div className="flex" style={{ marginBottom: 12, gap: 8 }}>
            <select value={target} onChange={(e) => setTarget(e.target.value)}
                    style={{ flex: 1 }}>
              {LANGUAGES.map(([c, n]) => (
                <option key={c} value={c}>→ {n}</option>
              ))}
            </select>
            <button className="btn primary sm"
                    onClick={() => void startDub()}
                    disabled={busy || dubJob?.state === 'running'
                              || dubJob?.state === 'queued'}>
              {dubJob?.state === 'running'
                ? <><span className="spin" /> Working</>
                : item?.dubbing_status === 'done' ? 'Re-dub' : 'Start dubbing'}
            </button>
          </div>

          {/* download status if not local */}
          {item && item.download_status !== 'done' && (
            <button className="btn sm mb" style={{ width: '100%' }}
                    onClick={async () => {
                      if (!item.source_url) return;
                      try {
                        await api.startDownload(item.source_url,
                                                { library_id: item.id });
                        pushToast('Download started', 'success');
                      } catch (e) { pushToast((e as Error).message, 'error'); }
                    }}>
              ⬇ Download for offline playback
            </button>
          )}
        </div>

        <div className="side-tabs">
          {(['status', 'original', 'translated', 'caption'] as const).map((t) => (
            <button key={t}
                    className={`side-tab ${tab === t ? 'active' : ''}`}
                    onClick={() => setTab(t)}>
              {t === 'status' ? 'Pipeline'
               : t === 'original' ? `Source${origSegs.length ? ` (${origSegs.length})` : ''}`
               : t === 'translated' ? `Translated${transSegs.length ? ` (${transSegs.length})` : ''}`
               : 'Captions'}
            </button>
          ))}
        </div>

        <div className="side-body">
          {tab === 'status' && (
            <>
              <h3>AI processing status</h3>
              {dubJob ? (
                <>
                  <div className="progress mb">
                    <div className={`bar ${dubJob.state === 'error' ? 'amber' : ''}`}
                         style={{ width: `${Math.round(dubJob.progress * 100)}%` }} />
                  </div>
                  <div className="progress-meta mb">
                    <span>{dubJob.message}</span>
                    <span className="mono">{Math.round(dubJob.progress * 100)}%</span>
                  </div>
                  {dubJob.error && (
                    <div className="error-text mb" style={{
                      background: 'var(--red-dim)', padding: '9px 11px',
                      borderRadius: 5,
                    }}>
                      {dubJob.error}
                    </div>
                  )}
                </>
              ) : (
                <p className="faint mb">No pipeline run yet for this video.</p>
              )}

              <div className="stage-list mt">
                {STAGES.map(([key, label], i) => {
                  const st = stageState(i);
                  return (
                    <div key={key} className={`stage ${st}`}>
                      <span className="bullet">
                        {st === 'done' ? '✓'
                         : st === 'error' ? '!'
                         : st === 'active' ? <span className="spin"
                            style={{ width: 9, height: 9, borderWidth: 1.5 }} />
                         : i + 1}
                      </span>
                      {label}
                      {st === 'active' && (
                        <span className="faint" style={{ marginLeft: 'auto' }}>
                          {dubJob?.message}
                        </span>
                      )}
                    </div>
                  );
                })}
              </div>

              <h3 className="mt">Audio tracks</h3>
              <div className="flex" style={{ flexWrap: 'wrap', gap: 8 }}>
                <button className="btn sm"
                        disabled={!item?.audio_urls?.original_audio}
                        onClick={() => void downloadAudio('original_audio')}>
                  ⬇ Original audio
                </button>
                <button className="btn sm"
                        disabled={!item?.audio_urls?.dubbed_audio}
                        onClick={() => void downloadAudio('dubbed_audio')}>
                  ⬇ Dubbed audio
                </button>
              </div>
              <p className="faint" style={{ marginTop: 6 }}>
                In the player use <span className="kbd">D</span> to switch
                original ↔ dubbed, <span className="kbd">C</span> for captions.
              </p>

              {item && item.download_status === 'done' && (
                <span className="badge green mt" style={{ display: 'inline-flex' }}>
                  ✓ Available offline
                </span>
              )}

              <h3 className="mt">Export</h3>
              <div className="flex" style={{ flexWrap: 'wrap', gap: 8 }}>
                <button className="btn sm" onClick={() => void exportSubs('original', 'srt')}
                        disabled={!origSegs.length}>Source .srt</button>
                <button className="btn sm" onClick={() => void exportSubs('original', 'vtt')}
                        disabled={!origSegs.length}>Source .vtt</button>
                <button className="btn sm" onClick={() => void exportSubs('translated', 'srt')}
                        disabled={!transSegs.length}>Translated .srt</button>
                <button className="btn sm" onClick={() => void exportSubs('translated', 'vtt')}
                        disabled={!transSegs.length}>Translated .vtt</button>
              </div>
            </>
          )}

          {tab === 'original' && (
            <TranscriptPane
              segs={origSegs}
              editing={editing?.kind === 'original' ? editing.idx : null}
              onEdit={(idx) => setEditing({ kind: 'original', idx })}
              onCancel={() => setEditing(null)}
              onChange={(idx, text) => {
                const next = origSegs.map((s, i) =>
                  i === idx ? { ...s, text } : s);
                setOrigSegs(next);
              }}
              onSave={() => { void saveSegments('original', origSegs);
                              setEditing(null); }}
              emptyText="Run transcription to generate the source transcript."
            />
          )}

          {tab === 'translated' && (
            <TranscriptPane
              segs={transSegs}
              editing={editing?.kind === 'translated' ? editing.idx : null}
              onEdit={(idx) => setEditing({ kind: 'translated', idx })}
              onCancel={() => setEditing(null)}
              onChange={(idx, text) => {
                const next = transSegs.map((s, i) =>
                  i === idx ? { ...s, text } : s);
                setTransSegs(next);
              }}
              onSave={() => { void saveSegments('translated', transSegs);
                              setEditing(null); }}
              showSource
              emptyText="Run translation to generate translated captions."
            />
          )}

          {tab === 'caption' && settings && (
            <CaptionSettings settings={settings} update={update} />
          )}
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
function TranscriptPane(props: {
  segs: Segment[];
  editing: number | null;
  onEdit: (idx: number) => void;
  onCancel: () => void;
  onChange: (idx: number, text: string) => void;
  onSave: () => void;
  emptyText: string;
  showSource?: boolean;
}) {
  const { segs, editing, showSource } = props;
  if (!segs.length) {
    return <div className="empty" style={{ padding: 30 }}>
      <div className="big">📝</div><p>{props.emptyText}</p>
    </div>;
  }
  return (
    <>
      <div className="flex-between mb">
        <span className="faint">{segs.length} segments — click to edit</span>
        {editing !== null && (
          <span className="flex" style={{ gap: 6 }}>
            <button className="btn sm ghost" onClick={props.onCancel}>Cancel</button>
            <button className="btn sm primary" onClick={props.onSave}>Save</button>
          </span>
        )}
      </div>
      {segs.map((s, i) => (
        <div key={i} className={`seg ${editing === i ? 'active' : ''}`}
             onClick={() => editing === null && props.onEdit(i)}>
          <div className="t">
            {fmtDuration(s.start)} → {fmtDuration(s.end)}
          </div>
          {editing === i ? (
            <textarea
              value={s.text}
              autoFocus
              onClick={(e) => e.stopPropagation()}
              onChange={(e) => props.onChange(i, e.target.value)}
            />
          ) : (
            <>
              {showSource && s.source_text && (
                <div className="s dim" style={{ marginBottom: 3 }}>
                  {s.source_text}
                </div>
              )}
              <div className="s">{s.text}</div>
            </>
          )}
        </div>
      ))}
    </>
  );
}

// ---------------------------------------------------------------------------
function CaptionSettings({ settings, update }: {
  settings: Record<string, unknown>;
  update: (p: Record<string, unknown>) => Promise<unknown>;
}) {
  const num = (k: string, d: number) =>
    typeof settings[k] === 'number' ? settings[k] as number : d;
  return (
    <>
      <h3>Subtitle appearance</h3>
      <div className="field-row">
        <div className="field">
          <label>Font</label>
          <select value={String(settings.subtitle_font)}
                  onChange={(e) => void update({ subtitle_font: e.target.value })}>
            <option value="Inter, system-ui, sans-serif">Inter</option>
            <option value="Arial, sans-serif">Arial</option>
            <option value="Georgia, serif">Georgia</option>
            <option value="'Courier New', monospace">Courier New</option>
            <option value="'Comic Sans MS', cursive">Comic Sans</option>
          </select>
        </div>
        <div className="field">
          <label>Size — {num('subtitle_font_size', 22)}px</label>
          <input type="range" min={12} max={48}
                 value={num('subtitle_font_size', 22)}
                 onChange={(e) =>
                   void update({ subtitle_font_size: parseInt(e.target.value, 10) })} />
        </div>
      </div>
      <div className="field-row">
        <div className="field">
          <label>Text color</label>
          <input type="color"
                 value={String(settings.subtitle_text_color || '#ffffff')}
                 onChange={(e) => void update({ subtitle_text_color: e.target.value })}
                 style={{ height: 36, padding: 3 }} />
        </div>
        <div className="field">
          <label>Background opacity —
            {Math.round(num('subtitle_background_opacity', 0.65) * 100)}%</label>
          <input type="range" min={0} max={100}
                 value={Math.round(num('subtitle_background_opacity', 0.65) * 100)}
                 onChange={(e) => void update({
                   subtitle_background_opacity: parseInt(e.target.value, 10) / 100 })} />
        </div>
      </div>
      <div className="field-row">
        <div className="field">
          <label>Position</label>
          <select value={String(settings.subtitle_position || 'bottom')}
                  onChange={(e) => void update({ subtitle_position: e.target.value })}>
            <option value="bottom">Bottom</option>
            <option value="middle">Middle</option>
            <option value="top">Top</option>
          </select>
        </div>
        <div className="field">
          <label>Max width — {num('subtitle_max_width', 80)}%</label>
          <input type="range" min={40} max={100}
                 value={num('subtitle_max_width', 80)}
                 onChange={(e) => void update({
                   subtitle_max_width: parseInt(e.target.value, 10) })} />
        </div>
      </div>
      <div className="field">
        <label>Timing offset — {num('subtitle_timing_offset_ms', 0)} ms
          {' '}(+ = later)</label>
        <input type="range" min={-3000} max={3000} step={100}
               value={num('subtitle_timing_offset_ms', 0)}
               onChange={(e) => void update({
                 subtitle_timing_offset_ms: parseInt(e.target.value, 10) })} />
      </div>

      <h3 className="mt">Caption toggles (independent of dubbing)</h3>
      {([
        ['original_captions', 'Original captions'],
        ['translated_captions', 'Translated captions'],
        ['dual_captions', 'Dual captions (both at once)'],
      ] as const).map(([k, label]) => (
        <label key={k} className="toggle-row">
          <span className="t-label">{label}</span>
          <span className="switch">
            <input type="checkbox" checked={Boolean(settings[k])}
                   onChange={(e) => void update({ [k]: e.target.checked })} />
            <span className="track" /><span className="thumb" />
          </span>
        </label>
      ))}

      <h3 className="mt">Audio track toggles</h3>
      {([
        ['original_audio', 'Original audio track'],
        ['dubbed_audio', 'Dubbed audio track'],
        ['background_preservation', 'Background music/SFX preservation'],
      ] as const).map(([k, label]) => (
        <label key={k} className="toggle-row">
          <span className="t-label">{label}</span>
          <span className="switch">
            <input type="checkbox" checked={Boolean(settings[k])}
                   onChange={(e) => void update({ [k]: e.target.checked })} />
            <span className="track" /><span className="thumb" />
          </span>
        </label>
      ))}
    </>
  );
}
