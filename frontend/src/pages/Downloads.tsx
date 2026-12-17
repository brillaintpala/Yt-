// Downloads: live progress (speed/ETA/size), pause/resume/cancel, storage.
import { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { Job } from '../api/client';
import { fmtBytes, fmtEta, pushToast, useJobs } from '../stores/appState';

export default function Downloads({ onNavigate }: {
  onNavigate: (page: string, params?: Record<string, string>) => void;
}) {
  const { map } = useJobs();
  const [local, setLocal] = useState<Job[]>([]);

  const refresh = () => api.listDownloads().then(({ jobs }) => setLocal(jobs))
    .catch(() => undefined);
  useEffect(() => {
    void refresh();
    const t = setInterval(() => void refresh(), 2500);
    return () => clearInterval(t);
  }, []);

  // merge live SSE state over polled list, keep server order (newest first)
  const jobs = local.map((j) => map[j.id] || j);

  const act = async (id: string, fn: (id: string) => Promise<unknown>,
                     label: string) => {
    try { await fn(id); pushToast(`${label} requested`, 'success'); }
    catch (e) { pushToast((e as Error).message, 'error'); }
    void refresh();
  };

  const active = jobs.filter((j) => ['queued', 'running', 'paused'].includes(j.state));
  const finished = jobs.filter((j) => !['queued', 'running', 'paused'].includes(j.state));

  return (
    <div>
      <div className="flex-between" style={{ marginBottom: 4 }}>
        <h1>Downloads</h1>
        <button className="btn sm ghost" onClick={() => void refresh()}>↻ Refresh</button>
      </div>
      <p className="sub">
        Resumable downloads with pause / resume / cancel. Partial files are
        kept so interrupted transfers continue where they stopped.
      </p>

      {active.length === 0 && finished.length === 0 && (
        <div className="empty">
          <div className="big">⬇️</div>
          <p>No downloads yet.</p>
          <button className="btn primary" onClick={() => onNavigate('home')}>
            Paste a URL to download
          </button>
        </div>
      )}

      {active.length > 0 && (
        <>
          <h2>Active ({active.length})</h2>
          <div className="list" style={{ marginBottom: 22 }}>
            {active.map((j) => (
              <div key={j.id} className="list-item"
                   style={{ flexDirection: 'column', alignItems: 'stretch' }}>
                <div className="flex-between" style={{ marginBottom: 8 }}>
                  <div className="grow">
                    <div className="title">
                      {String(j.payload?.filename || j.payload?.url || j.id)}
                    </div>
                    <div className="meta">
                      <span className={`badge ${
                        j.state === 'paused' ? 'amber'
                        : j.state === 'running' ? 'blue' : ''}`}>
                        {j.state}
                      </span>
                      <span>{fmtBytes(j.downloaded_bytes)}
                        {j.total_bytes > 0 && ` / ${fmtBytes(j.total_bytes)}`}</span>
                      {j.speed > 0 && <span>{fmtBytes(j.speed)}/s</span>}
                      {j.eta > 0 && <span>ETA {fmtEta(j.eta)}</span>}
                      <span>{j.message}</span>
                    </div>
                  </div>
                  <div className="flex" style={{ gap: 6 }}>
                    {j.state === 'running' || j.state === 'queued' ? (
                      <button className="btn sm"
                              onClick={() => act(j.id, api.pauseDownload, 'Pause')}>
                        ⏸ Pause
                      </button>
                    ) : (
                      <button className="btn sm"
                              onClick={() => act(j.id, api.resumeDownload, 'Resume')}>
                        ▶ Resume
                      </button>
                    )}
                    <button className="btn sm danger"
                            onClick={() => act(j.id, api.cancelDownload, 'Cancel')}>
                      ✕ Cancel
                    </button>
                  </div>
                </div>
                <div className="progress">
                  <div className={`bar ${j.state === 'paused' ? 'amber' : ''}`}
                       style={{ width: `${Math.round(j.progress * 100)}%` }} />
                </div>
                <div className="progress-meta">
                  <span>{(j.progress * 100).toFixed(1)}%</span>
                  <span className="mono">{j.id}</span>
                </div>
              </div>
            ))}
          </div>
        </>
      )}

      {finished.length > 0 && (
        <>
          <h2>History</h2>
          <div className="list">
            {finished.map((j) => (
              <div key={j.id} className="list-item">
                <div className="grow">
                  <div className="title">
                    {String(j.payload?.filename || j.payload?.url || j.id)}
                  </div>
                  <div className="meta">
                    <span className={`badge ${
                      j.state === 'done' ? 'green'
                      : j.state === 'canceled' ? '' : 'red'}`}>
                      {j.state}
                    </span>
                    <span>{j.message}</span>
                    <span className="faint">{j.payload?.result_path
                      ? 'stored in library' : ''}</span>
                  </div>
                  {j.error && <div className="error-text" style={{ marginTop: 4 }}>
                    {j.error}</div>}
                </div>
                {j.state === 'done' && j.library_id && (
                  <button className="btn sm"
                          onClick={() => onNavigate('dub', { id: String(j.library_id) })}>
                    Open
                  </button>
                )}
                {j.state === 'done' && !j.library_id && (
                  <span className="badge green">done</span>
                )}
              </div>
            ))}
          </div>
        </>
      )}
    </div>
  );
}
