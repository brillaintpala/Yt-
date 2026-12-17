// Media Library: videos, audio, transcripts, subtitles, per-file deletion.
import { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { LibraryItem } from '../api/client';
import { fmtBytes, fmtDuration, pushToast, timeAgo } from '../stores/appState';

const KIND_LABEL: Record<string, string> = {
  video: 'Video',
  original_audio: 'Original audio',
  dubbed_audio: 'Dubbed audio',
  transcript_src: 'Source transcript',
  transcript_dst: 'Translated transcript',
  subtitle_src: 'Source subtitles',
  subtitle_dst: 'Translated subtitles',
  thumbnail: 'Thumbnail',
};

export default function Library({ onNavigate }: {
  onNavigate: (page: string, params?: Record<string, string>) => void;
}) {
  const [items, setItems] = useState<LibraryItem[]>([]);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [filter, setFilter] = useState<'all' | 'downloaded' | 'dubbed'>('all');

  const refresh = () => api.listLibrary().then(({ items: its }) => setItems(its))
    .catch(() => undefined);
  useEffect(() => { void refresh(); const t = setInterval(() => void refresh(), 5000);
    return () => clearInterval(t); }, []);

  const deleteFile = async (id: string, kind: string) => {
    if (!window.confirm(
      `Delete ${KIND_LABEL[kind] || kind}? The original video is kept.`)) return;
    try {
      await api.deleteLibraryFile(id, kind);
      pushToast('File deleted', 'success');
      void refresh();
    } catch (e) { pushToast((e as Error).message, 'error'); }
  };

  const deleteItem = async (it: LibraryItem) => {
    if (!window.confirm(
      `Remove "${it.title || 'this item'}" and ALL its files from the library?`)) return;
    try {
      await api.deleteLibraryItem(it.id);
      pushToast('Removed from library', 'success');
      void refresh();
    } catch (e) { pushToast((e as Error).message, 'error'); }
  };

  const filtered = items.filter((i) =>
    filter === 'all' ? true
    : filter === 'downloaded' ? i.download_status === 'done'
    : i.dubbing_status === 'done');

  return (
    <div>
      <div className="flex-between" style={{ marginBottom: 4 }}>
        <h1>Media Library</h1>
        <div className="flex" style={{ gap: 6 }}>
          {(['all', 'downloaded', 'dubbed'] as const).map((f) => (
            <button key={f}
                    className={`pill ${filter === f ? 'on' : ''}`}
                    onClick={() => setFilter(f)}>
              {f === 'all' ? `All (${items.length})`
               : f === 'downloaded'
                 ? `Offline (${items.filter((i) => i.download_status === 'done').length})`
                 : `Dubbed (${items.filter((i) => i.dubbing_status === 'done').length})`}
            </button>
          ))}
        </div>
      </div>
      <p className="sub">
        Every downloaded video, generated track and subtitle file — delete
        individual generated files without touching the original video.
      </p>

      {filtered.length === 0 && (
        <div className="empty">
          <div className="big">🗄️</div>
          <p>Library is empty.</p>
          <button className="btn primary" onClick={() => onNavigate('home')}>
            Add a video
          </button>
        </div>
      )}

      <div className="list">
        {filtered.map((it) => (
          <div key={it.id}>
            <div className="list-item">
              {it.thumbnail_url ? (
                <img className="thumb" src={it.thumbnail_url} alt="" />
              ) : (
                <div className="thumb placeholder">▶</div>
              )}
              <div className="grow" style={{ cursor: 'pointer' }}
                   onClick={() => onNavigate('dub', { id: it.id })}>
                <div className="title">{it.title || it.source_url || 'Untitled'}</div>
                <div className="meta">
                  <span>⏱ {fmtDuration(it.duration)}</span>
                  {it.source_language && (
                    <span>🌐 {it.source_language} → {it.target_language || '?'}</span>
                  )}
                  <span className={`badge ${
                    it.download_status === 'done' ? 'green'
                    : it.download_status === 'error' ? 'red' : ''}`}>
                    {it.download_status === 'done' ? 'offline'
                     : it.download_status === 'none' ? 'streaming only'
                     : it.download_status}
                  </span>
                  <span className={`badge ${
                    it.dubbing_status === 'done' ? 'blue'
                    : it.dubbing_status === 'error' ? 'red'
                    : it.dubbing_status === 'processing' ? 'amber' : ''}`}>
                    {it.dubbing_status === 'processing' ? 'dubbing…'
                     : it.dubbing_status === 'done' ? 'dubbed'
                     : it.dubbing_status === 'error' ? 'dub error'
                     : 'not dubbed'}
                  </span>
                  <span className="faint">{timeAgo(it.created_at)}</span>
                </div>
              </div>
              <div className="flex" style={{ gap: 6 }}>
                <button className="btn sm"
                        onClick={() => setExpanded(expanded === it.id ? null : it.id)}>
                  {expanded === it.id ? 'Hide files' : `Files (${it.files.length})`}
                </button>
                <button className="btn sm danger"
                        onClick={() => void deleteItem(it)}>
                  Remove
                </button>
              </div>
            </div>

            {expanded === it.id && (
              <div className="card" style={{ marginLeft: 30, marginTop: -4 }}>
                <div className="card-head"><h3 style={{ margin: 0 }}>
                  Generated files</h3></div>
                {it.files.length === 0 && (
                  <p className="faint">No files yet.</p>
                )}
                <div className="list">
                  {it.files.map((f) => {
                    const rel = f.path.split('/').slice(-1)[0];
                    const kind = f.kind;
                    return (
                      <div key={kind} className="list-item"
                           style={{ padding: '8px 12px' }}>
                        <span className="badge">
                          {KIND_LABEL[kind] || kind}
                        </span>
                        <div className="grow">
                          <div className="title" style={{ fontSize: 12.5 }}>
                            {rel}
                          </div>
                          <div className="meta">
                            <span>{fmtBytes(f.size)}</span>
                          </div>
                        </div>
                        {['video', 'thumbnail'].includes(kind) ? (
                          <span className="faint">protected</span>
                        ) : (
                          <>
                            <a className="btn sm ghost"
                               href={`/media/${f.path.split('/media/').pop()}`}
                               download>⬇</a>
                            <button className="btn sm danger"
                                    onClick={() => void deleteFile(it.id, kind)}>
                              Delete
                            </button>
                          </>
                        )}
                      </div>
                    );
                  })}
                </div>
                {it.transcript_original && (
                  <p className="faint mt">
                    Source transcript: {it.transcript_original.length} segments
                    {it.transcript_translated
                      ? ` · translated: ${it.transcript_translated.length} segments`
                      : ''}
                  </p>
                )}
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}
