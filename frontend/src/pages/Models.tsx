// Offline Models: download/remove models, sizes, storage, CPU/RAM, engines.
import { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { ModelInfo, SystemInfo } from '../api/client';
import { fmtBytes, pushToast, useJobs } from '../stores/appState';

type ModelProgress = {
  progress: number; speed: number; state: string; error: string | null;
};

export default function Models() {
  const [models, setModels] = useState<ModelInfo[]>([]);
  const [storage, setStorage] = useState<SystemInfo['storage'] | null>(null);
  const [engines, setEngines] = useState<SystemInfo['engines']>({});
  const [progress, setProgress] = useState<Record<string, ModelProgress>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const { map } = useJobs();

  const refresh = () => api.listModels().then((r) => {
    setModels(r.models);
    setStorage(r.storage);
    setEngines(r.engines);
  }).catch(() => undefined);

  useEffect(() => {
    void refresh();
    const t = setInterval(() => void refresh(), 4000);
    return () => clearInterval(t);
  }, []);

  // merge live model-download jobs into progress map
  useEffect(() => {
    const next: Record<string, ModelProgress> = {};
    for (const j of Object.values(map)) {
      if (j.type === 'model_download' && j.payload?.model_id) {
        next[String(j.payload.model_id)] = {
          progress: j.progress, speed: j.speed, state: j.state,
          error: j.error,
        };
      }
    }
    if (Object.keys(next).length) setProgress((p) => ({ ...p, ...next }));
  }, [map]); // eslint-disable-line react-hooks/exhaustive-deps

  const download = async (id: string) => {
    setBusy(id);
    try {
      const { job_id } = await api.downloadModel(id);
      pushToast('Model download started', 'success');
      setProgress((p) => ({ ...p, [id]: {
        progress: 0, speed: 0, state: 'running', error: null } }));
      // poll this job until it finishes
      const poll = setInterval(async () => {
        try {
          const s = await api.modelDownloadStatus(job_id);
          setProgress((p) => ({ ...p, [id]: {
            progress: s.progress, speed: s.speed, state: s.state,
            error: s.error } }));
          if (['done', 'error', 'canceled'].includes(s.state)) {
            clearInterval(poll);
            setBusy(null);
            void refresh();
            if (s.state === 'error') pushToast(s.error || 'Download failed', 'error');
            if (s.state === 'done') pushToast('Model installed', 'success');
          }
        } catch { clearInterval(poll); setBusy(null); void refresh(); }
      }, 700);
    } catch (e) {
      pushToast((e as Error).message, 'error');
      setBusy(null);
    }
  };

  const remove = async (id: string) => {
    if (!window.confirm('Remove this model? Offline features using it will stop working until re-downloaded.')) return;
    try {
      await api.removeModel(id);
      pushToast('Model removed', 'success');
      void refresh();
    } catch (e) { pushToast((e as Error).message, 'error'); }
  };

  const groups = [
    { kind: 'asr', label: '🎙 Transcription (ASR)', hint: 'Whisper.cpp models' },
    { kind: 'tts', label: '🔊 Voice synthesis (TTS)', hint: 'Piper neural voices' },
    { kind: 'translation', label: '🌐 Translation', hint: 'Argos Translate packages' },
  ] as const;

  const pct = storage && storage.disk_total > 0
    ? Math.round((storage.disk_used / storage.disk_total) * 100) : 0;

  return (
    <div>
      <h1>Offline Models</h1>
      <p className="sub">
        Download everything the offline pipeline needs. Nothing is fetched
        without your explicit action — the app never silently downloads.
      </p>

      {/* storage + hardware */}
      <div className="stats mb">
        <div className="stat">
          <div className="v">{storage ? fmtBytes(storage.models_bytes) : '–'}</div>
          <div className="k">Models on disk</div>
        </div>
        <div className="stat">
          <div className="v">{storage ? fmtBytes(storage.disk_free) : '–'}</div>
          <div className="k">Free disk</div>
        </div>
        <div className="stat">
          <div className="v">{storage ? `${pct}%` : '–'}</div>
          <div className="k">Disk used</div>
        </div>
        <div className="stat">
          <div className="v">{storage ? `${storage.cpu_percent}%` : '–'}</div>
          <div className="k">CPU</div>
        </div>
        <div className="stat">
          <div className="v">{storage
            ? `${Math.round(storage.memory.percent)}%` : '–'}</div>
          <div className="k">RAM {storage
            ? `(${fmtBytes(storage.memory.available)} free)` : ''}</div>
        </div>
        <div className="stat">
          <div className="v" style={{ fontSize: 13 }}>
            {Object.entries(engines).map(([k, v]) =>
              `${v.available ? '✓' : '✗'} ${k}`).join('  ')}
          </div>
          <div className="k">Engines</div>
        </div>
      </div>

      {Object.entries(engines).map(([name, info]) => (
        !info.available && (
          <div key={name} className="card" style={{
            borderColor: 'rgba(251,191,36,0.4)', marginBottom: 10, padding: 12 }}>
            <strong style={{ color: 'var(--amber)' }}>{name} unavailable</strong>
            <div className="faint">{info.error}</div>
          </div>
        )
      ))}

      {groups.map((g) => {
        const list = models.filter((m) => m.kind === g.kind);
        if (!list.length) return null;
        return (
          <div className="card" key={g.kind}>
            <div className="card-head">
              <h2 style={{ margin: 0 }}>{g.label}</h2>
              <span className="faint">{g.hint}</span>
            </div>
            <div className="list">
              {list.map((m) => {
                const prog = progress[m.id];
                const downloading = prog && ['running', 'queued'].includes(prog.state);
                return (
                  <div key={m.id} className="list-item"
                       style={{ flexDirection: 'column',
                                alignItems: 'stretch', gap: 8 }}>
                    <div className="flex-between">
                      <div className="grow">
                        <div className="title flex" style={{ gap: 8 }}>
                          {m.name}
                          {m.installed && (
                            <span className={`badge ${
                              m.verified === false ? 'amber' : 'green'}`}>
                              {m.verified === false ? 'installed (unverified)'
                               : '✓ installed'}
                            </span>
                          )}
                        </div>
                        <div className="meta">
                          <span>{fmtBytes(m.size_bytes)}</span>
                          {m.installed && m.actual_size > 0 && (
                            <span>on disk: {fmtBytes(m.actual_size)}</span>
                          )}
                          {m.kind === 'tts' && Boolean(m.extra?.language) && (
                            <span>{String(m.extra?.language ?? '')}</span>
                          )}
                          {m.kind === 'translation' && (
                            <span>{String(m.extra?.from_code ?? '?')} →{' '}
                              {String(m.extra?.to_code ?? '?')}</span>
                          )}
                        </div>
                      </div>
                      <div className="flex" style={{ gap: 7 }}>
                        {!m.installed ? (
                          downloading ? (
                            <button className="btn sm" disabled>
                              <span className="spin" /> {Math.round(prog.progress * 100)}%
                            </button>
                          ) : (
                            <button className="btn sm primary"
                                    disabled={busy === m.id}
                                    onClick={() => void download(m.id)}>
                              ⬇ Download
                            </button>
                          )
                        ) : (
                          <>
                            <button className="btn sm ghost"
                                    onClick={() => void refresh()}
                                    title="Re-verify checksum">
                              Verify
                            </button>
                            <button className="btn sm danger"
                                    onClick={() => void remove(m.id)}>
                              Remove
                            </button>
                          </>
                        )}
                      </div>
                    </div>

                    {downloading && (
                      <>
                        <div className="progress">
                          <div className="bar"
                               style={{ width: `${Math.round(prog.progress * 100)}%` }} />
                        </div>
                        <div className="progress-meta">
                          <span>{fmtBytes(Math.round(prog.progress * m.size_bytes))}
                            {prog.speed > 0 && ` · ${fmtBytes(prog.speed)}/s`}</span>
                          <span>{Math.round(prog.progress * 100)}%</span>
                        </div>
                      </>
                    )}
                    {prog?.state === 'error' && (
                      <div className="error-text">{prog.error}</div>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        );
      })}

      <div className="card">
        <h2>How offline mode works</h2>
        <p className="muted" style={{ fontSize: 13, lineHeight: 1.65 }}>
          With <strong>Offline</strong> mode selected in Settings, the entire
          pipeline runs locally: Whisper.cpp transcribes, Argos Translate
          translates, Piper generates speech, and FFmpeg mixes the final
          track. No API calls are made. Missing models produce a clear error
          naming exactly what to install — never a silent network request.
        </p>
      </div>
    </div>
  );
}
