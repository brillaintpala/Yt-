// Home: URL input, target language, start dubbing, recent + downloaded media.
import { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { LibraryItem, VideoInfo } from '../api/client';
import { fmtDuration, pushToast, timeAgo, useSettings } from '../stores/appState';

const LANGUAGES: Array<{ code: string; name: string }> = [
  { code: 'en', name: 'English' },
  { code: 'es', name: 'Spanish' },
  { code: 'fr', name: 'French' },
  { code: 'de', name: 'German' },
  { code: 'it', name: 'Italian' },
  { code: 'pt', name: 'Portuguese' },
  { code: 'ru', name: 'Russian' },
  { code: 'zh', name: 'Chinese' },
  { code: 'ja', name: 'Japanese' },
  { code: 'ko', name: 'Korean' },
  { code: 'hi', name: 'Hindi' },
  { code: 'ar', name: 'Arabic' },
  { code: 'tr', name: 'Turkish' },
  { code: 'nl', name: 'Dutch' },
  { code: 'pl', name: 'Polish' },
  { code: 'uk', name: 'Ukrainian' },
];

interface Props {
  onNavigate: (page: string, params?: Record<string, string>) => void;
}

export default function Home({ onNavigate }: Props) {
  const { settings, update } = useSettings();
  const [url, setUrl] = useState('');
  const [target, setTarget] = useState('es');
  const [info, setInfo] = useState<VideoInfo | null>(null);
  const [loading, setLoading] = useState(false);
  const [items, setItems] = useState<LibraryItem[]>([]);

  const refresh = () => {
    api.listLibrary().then(({ items: its }) => setItems(its)).catch(() => undefined);
  };
  useEffect(refresh, []);

  const fetchInfo = async () => {
    if (!url.trim()) return;
    setLoading(true);
    setInfo(null);
    try {
      const vi = await api.videoInfo(url.trim());
      setInfo(vi);
    } catch (e) {
      pushToast((e as Error).message, 'error');
    } finally {
      setLoading(false);
    }
  };

  const startDubbing = async () => {
    if (!url.trim()) return;
    setLoading(true);
    try {
      const { library_id } = await api.startDubbing({
        url: url.trim(),
        target_language: target,
      });
      // the pipeline downloads the video itself when no local file exists,
      // so no separate download job is needed here (avoids a double fetch)
      pushToast('Dubbing job started', 'success');
      onNavigate('dub', { id: library_id });
    } catch (e) {
      pushToast((e as Error).message, 'error');
    } finally {
      setLoading(false);
    }
  };

  const downloadOnly = async () => {
    if (!url.trim()) return;
    setLoading(true);
    try {
      const { library_id, job_id } = await api.startDownload(url.trim());
      pushToast(`Download started (${job_id.slice(0, 8)}…)`, 'success');
      onNavigate('downloads');
      void library_id;
    } catch (e) {
      pushToast((e as Error).message, 'error');
    } finally {
      setLoading(false);
    }
  };

  const recent = items.slice(0, 8);
  const downloaded = items.filter((i) => i.download_status === 'done');

  return (
    <div>
      <h1>Dub a video</h1>
      <p className="sub">
        Paste a YouTube URL, fetch it, transcribe, translate and generate a
        dubbed track — online, offline, or hybrid.
      </p>

      <div className="url-bar">
        <input
          type="url"
          placeholder="https://www.youtube.com/watch?v=…"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && void fetchInfo()}
          spellCheck={false}
        />
        <button className="btn" onClick={() => void fetchInfo()} disabled={loading || !url.trim()}>
          {loading && !info ? <span className="spin" /> : null} Fetch info
        </button>
        <button
          className="btn primary"
          onClick={() => void startDubbing()}
          disabled={loading || !url.trim()}
        >
          Start dubbing
        </button>
      </div>

      <div className="flex" style={{ marginBottom: 18, flexWrap: 'wrap' }}>
        <label style={{ marginBottom: 0 }}>Target language</label>
        <select
          style={{ width: 210 }}
          value={target}
          onChange={(e) => setTarget(e.target.value)}
        >
          {LANGUAGES.map((l) => (
            <option key={l.code} value={l.code}>{l.name}</option>
          ))}
        </select>
        <button className="btn sm" onClick={() => void downloadOnly()}
                disabled={!url.trim()}>
          Download only
        </button>
        {info && (
          <span className="faint">
            {info.is_youtube ? 'YouTube source' : info.extractor} ·{' '}
            {info.formats.length} formats
          </span>
        )}
      </div>

      {info && (
        <div className="vi">
          {info.thumbnail ? (
            <img src={info.thumbnail} alt="" />
          ) : (
            <div className="vi-thumb placeholder" style={{
              width: 168, height: 94, background: 'var(--bg-elev2)',
              borderRadius: 5, display: 'grid', placeItems: 'center',
            }}>🎬</div>
          )}
          <div style={{ flex: 1, minWidth: 0 }}>
            <div className="vi-title">{info.title}</div>
            <div className="vi-meta">
              <span>⏱ {fmtDuration(info.duration)}</span>
              <span>👤 {info.uploader || '–'}</span>
              {info.language && <span>🌐 {info.language}</span>}
              {info.subtitle_languages.length > 0 && (
                <span>💬 {info.subtitle_languages.slice(0, 5).join(', ')}</span>
              )}
            </div>
            <div className="flex" style={{ flexWrap: 'wrap', gap: 7 }}>
              <button className="btn sm primary"
                      onClick={() => void startDubbing()}>
                Dub to {LANGUAGES.find((l) => l.code === target)?.name}
              </button>
              <button className="btn sm" onClick={() => void downloadOnly()}>
                Download
              </button>
              <button className="btn sm ghost"
                      onClick={() => onNavigate('dub', { url: url.trim() })}>
                Open in studio →
              </button>
            </div>
          </div>
        </div>
      )}

      {recent.length > 0 && (
        <>
          <h2 className="mt">Recent videos</h2>
          <div className="recent-grid" style={{ marginBottom: 22 }}>
            {recent.map((it) => (
              <div
                key={it.id}
                className="recent-card"
                onClick={() => onNavigate('dub', { id: it.id })}
              >
                {it.thumbnail_url ? (
                  <img className="rc-thumb" src={it.thumbnail_url} alt="" />
                ) : (
                  <div className="rc-thumb placeholder">🎬</div>
                )}
                <div className="rc-body">
                  <div className="rc-title">{it.title || it.source_url || 'Untitled'}</div>
                  <div className="rc-meta">
                    {it.download_status === 'done' && (
                      <span className="badge green">offline</span>
                    )}
                    {it.dubbing_status === 'done' && (
                      <span className="badge blue">dubbed</span>
                    )}
                    {it.dubbing_status === 'processing' && (
                      <span className="badge amber">dubbing…</span>
                    )}
                    <span className="faint">{timeAgo(it.created_at)}</span>
                  </div>
                </div>
              </div>
            ))}
          </div>
        </>
      )}

      {downloaded.length > 0 && (
        <>
          <h2>Quick access — downloaded</h2>
          <div className="list">
            {downloaded.slice(0, 5).map((it) => (
              <div key={it.id} className="list-item"
                   onClick={() => onNavigate('dub', { id: it.id })}
                   style={{ cursor: 'pointer' }}>
                {it.thumbnail_url ? (
                  <img className="thumb" src={it.thumbnail_url} alt="" />
                ) : (
                  <div className="thumb placeholder">▶</div>
                )}
                <div className="grow">
                  <div className="title">{it.title || 'Untitled'}</div>
                  <div className="meta">
                    <span>{fmtDuration(it.duration)}</span>
                    {it.source_language && <span>{it.source_language} → {it.target_language || '?'}</span>}
                    <span className="badge green">plays offline</span>
                  </div>
                </div>
                <button className="btn sm"
                        onClick={(e) => { e.stopPropagation();
                          onNavigate('dub', { id: it.id }); }}>
                  Open
                </button>
              </div>
            ))}
          </div>
        </>
      )}

      {items.length === 0 && !info && (
        <div className="empty">
          <div className="big">🎥</div>
          <p>No videos yet. Paste a URL above to get started.</p>
          <button className="btn" onClick={() => onNavigate('settings')}>
            Configure AI providers
          </button>
        </div>
      )}

      {/* quick toggles — every feature independently configurable */}
      {settings && (
        <div className="card mt">
          <div className="card-head"><h2>Quick toggles</h2>
            <button className="btn sm ghost"
                    onClick={() => onNavigate('settings')}>
              All settings →
            </button>
          </div>
          <div className="grid-3">
            {([
              ['auto_transcription', 'Auto transcription'],
              ['auto_translation', 'Auto translation'],
              ['auto_dubbing', 'Auto dubbing'],
              ['original_captions', 'Original captions'],
              ['translated_captions', 'Translated captions'],
              ['background_preservation', 'Preserve background'],
            ] as const).map(([key, label]) => (
              <label key={key} className="toggle-row" style={{ border: 'none' }}>
                <span className="t-label">{label}</span>
                <span className="switch">
                  <input
                    type="checkbox"
                    checked={Boolean(settings[key])}
                    onChange={(e) => void update({ [key]: e.target.checked })}
                  />
                  <span className="track" /><span className="thumb" />
                </span>
              </label>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
