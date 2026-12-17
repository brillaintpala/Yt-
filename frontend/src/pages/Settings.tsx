// Settings: ~20 independent feature toggles, NVIDIA key, providers, storage.
import { useEffect, useState } from 'react';
import { api } from '../api/client';
import type { NvidiaStatus, Settings as S } from '../api/client';
import { pushToast, useSettings } from '../stores/appState';

const TOGGLES: Array<{ key: keyof S; label: string; desc: string; group: string }> = [
  // transcription & understanding
  { key: 'auto_transcription', label: 'Auto transcription',
    desc: 'Transcribe audio automatically when a video is added', group: 'Understanding' },
  { key: 'auto_translation', label: 'Auto translation',
    desc: 'Translate the transcript as soon as it exists', group: 'Understanding' },
  { key: 'auto_language_detection', label: 'Auto language detection',
    desc: 'Detect the source language automatically', group: 'Understanding' },
  // voice & dubbing
  { key: 'ai_voice_generation', label: 'AI voice generation',
    desc: 'Synthesize dubbed speech with the selected TTS engine', group: 'Dubbing' },
  { key: 'auto_dubbing', label: 'Auto dubbing',
    desc: 'Run the full dubbing pipeline automatically after download',
    group: 'Dubbing' },
  { key: 'auto_subtitle_sync', label: 'Auto subtitle sync',
    desc: 'Sync subtitle timing to the translated speech', group: 'Dubbing' },
  { key: 'original_audio', label: 'Original audio track',
    desc: 'Keep the source audio available as a switchable track', group: 'Dubbing' },
  { key: 'dubbed_audio', label: 'Dubbed audio track',
    desc: 'Enable the generated dubbed track', group: 'Dubbing' },
  { key: 'background_preservation', label: 'Background preservation',
    desc: 'Duck speech over background music/SFX instead of muting them',
    group: 'Dubbing' },
  // captions
  { key: 'original_captions', label: 'Original captions',
    desc: 'Show captions in the source language — independent of dubbing',
    group: 'Captions' },
  { key: 'translated_captions', label: 'Translated captions',
    desc: 'Show captions in the target language — independent of dubbing',
    group: 'Captions' },
  { key: 'dual_captions', label: 'Dual captions',
    desc: 'Show source and translation together', group: 'Captions' },
  { key: 'save_transcript', label: 'Save transcript',
    desc: 'Persist the transcript to the library', group: 'Captions' },
  { key: 'save_translated_subtitles', label: 'Save translated subtitles',
    desc: 'Write translated SRT/VTT files next to the video', group: 'Captions' },
  { key: 'save_dubbed_audio', label: 'Save dubbed audio',
    desc: 'Store generated voice tracks in the library', group: 'Captions' },
  // downloads & playback
  { key: 'auto_download', label: 'Auto download',
    desc: 'Start downloading as soon as dubbing begins', group: 'Downloads & playback' },
  { key: 'auto_play_after_download', label: 'Auto-play after download',
    desc: 'Open the player when a download finishes', group: 'Downloads & playback' },
  { key: 'resume_playback', label: 'Resume playback',
    desc: 'Remember position per video and resume where you left off',
    group: 'Downloads & playback' },
  // offline
  { key: 'offline_processing', label: 'Prefer offline processing',
    desc: 'Use local engines when available instead of API calls',
    group: 'Offline' },
];

const GROUPS = ['Understanding', 'Dubbing', 'Captions', 'Downloads & playback', 'Offline'];

export default function SettingsPage() {
  const { settings, update } = useSettings();
  const [nvidia, setNvidia] = useState<NvidiaStatus | null>(null);
  const [apiKey, setApiKey] = useState('');
  const [testing, setTesting] = useState(false);

  const refreshNvidia = () => api.nvidiaStatus().then(setNvidia).catch(() => undefined);
  useEffect(() => { void refreshNvidia(); }, []);

  if (!settings) return <div className="empty"><p>Loading…</p></div>;

  const setMode = (mode: 'online' | 'offline' | 'hybrid') =>
    void update({ processing_mode: mode, offline_processing: mode !== 'online' });

  const saveKey = async () => {
    if (!apiKey.trim()) return;
    setTesting(true);
    try {
      await api.setNvidiaKey(apiKey.trim());
      setApiKey('');
      pushToast('API key saved — verifying against NVIDIA…', 'success');
      await refreshNvidia();
      if (nvidia?.discovery_ok === false && nvidia?.discovery_error) {
        pushToast(`Key saved but discovery failed: ${nvidia.discovery_error}`, 'error');
      } else {
        pushToast('NVIDIA API connected', 'success');
      }
    } catch (e) {
      pushToast((e as Error).message, 'error');
    } finally { setTesting(false); }
  };

  const num = (k: keyof S, d: number) =>
    typeof settings[k] === 'number' ? settings[k] as number : d;

  return (
    <div style={{ maxWidth: 900 }}>
      <h1>Settings</h1>
      <p className="sub">
        Everything is persisted locally and survives restarts. Toggles are
        independent — captions never disable dubbing, and vice versa.
      </p>

      {/* -------- processing mode -------- */}
      <div className="card">
        <div className="card-head"><h2>Processing mode</h2></div>
        <div className="flex" style={{ gap: 8, marginBottom: 8 }}>
          {(['online', 'offline', 'hybrid'] as const).map((m) => (
            <button key={m}
                    className={`btn ${settings.processing_mode === m ? 'primary' : ''}`}
                    onClick={() => setMode(m)}>
              {m === 'online' ? '☁ Online'
               : m === 'offline' ? '🖥 Offline'
               : '⇄ Hybrid'}
            </button>
          ))}
        </div>
        <p className="faint">
          {settings.processing_mode === 'online'
            ? 'AI providers (NVIDIA) handle transcription, translation and voice. Requires a valid API key.'
            : settings.processing_mode === 'offline'
              ? 'Everything runs locally (Whisper.cpp, Argos, Piper). No network AI calls are ever made.'
              : 'Offline engines first; NVIDIA APIs only for capabilities that are unavailable locally (e.g. missing language pairs).'}
        </p>

        <div className="field-row mt">
          <div className="field">
            <label>Transcription provider</label>
            <select value={String(settings.transcription_provider)}
                    onChange={(e) => void update({ transcription_provider: e.target.value })}>
              <option value="auto">Auto (mode decides)</option>
              <option value="offline">Offline (Whisper.cpp)</option>
              <option value="nvidia">NVIDIA API</option>
            </select>
          </div>
          <div className="field">
            <label>Translation provider</label>
            <select value={String(settings.translation_provider)}
                    onChange={(e) => void update({ translation_provider: e.target.value })}>
              <option value="auto">Auto (mode decides)</option>
              <option value="offline">Offline (Argos)</option>
              <option value="nvidia">NVIDIA API</option>
            </select>
          </div>
          <div className="field">
            <label>Voice provider</label>
            <select value={String(settings.tts_provider)}
                    onChange={(e) => void update({ tts_provider: e.target.value })}>
              <option value="auto">Auto (mode decides)</option>
              <option value="offline">Offline (Piper)</option>
              <option value="nvidia">NVIDIA API</option>
            </select>
          </div>
        </div>
      </div>

      {/* -------- NVIDIA -------- */}
      <div className="card">
        <div className="card-head">
          <h2>NVIDIA API</h2>
          <span className={`badge ${nvidia?.configured ? 'green' : ''}`}>
            {nvidia?.configured ? `connected ${nvidia.key_masked || ''}`
             : 'not configured'}
          </span>
        </div>

        <div className="field">
          <label>
            API key — get one at build.nvidia.com · stored server-side in
            data/secrets.json (never sent to the browser after save)
          </label>
          <div className="flex">
            <input type="password"
                   placeholder={nvidia?.configured
                     ? `Key on file: ${nvidia.key_masked}` : 'nvapi-…'}
                   value={apiKey}
                   onChange={(e) => setApiKey(e.target.value)}
                   onKeyDown={(e) => e.key === 'Enter' && void saveKey()} />
            <button className="btn primary" onClick={() => void saveKey()}
                    disabled={testing || !apiKey.trim()}>
              {testing ? <span className="spin" /> : 'Save key'}
            </button>
            {nvidia?.configured && (
              <button className="btn danger"
                      onClick={async () => {
                        await api.clearNvidiaKey();
                        pushToast('Key removed', 'success');
                        void refreshNvidia();
                      }}>
                Remove
              </button>
            )}
          </div>
          {nvidia?.discovery_ok === false && nvidia?.discovery_error && (
            <p className="error-text" style={{ marginTop: 7 }}>
              Discovery failed: {nvidia.discovery_error}
            </p>
          )}
        </div>

        {nvidia?.stats && (
          <div className="stats">
            <div className="stat"><div className="v">{nvidia.stats.calls}</div>
              <div className="k">API calls</div></div>
            <div className="stat"><div className="v">{nvidia.stats.cache_hits}</div>
              <div className="k">Cache hits</div></div>
            <div className="stat"><div className="v">{nvidia.stats.rate_limits}</div>
              <div className="k">Rate limited</div></div>
            <div className="stat"><div className="v">{nvidia.stats.errors}</div>
              <div className="k">Errors</div></div>
            <div className="stat"><div className="v">
              {nvidia.stats.avg_latency_ms
                ? `${Math.round(nvidia.stats.avg_latency_ms)}ms` : '–'}</div>
              <div className="k">Avg latency</div></div>
          </div>
        )}

        {nvidia?.configured && nvidia?.models && (
          <p className="faint mt">
            Discovered {nvidia.models.total} models ·
            {' '}{nvidia.models.asr.length} ASR ·
            {' '}{nvidia.models.tts.length} TTS ·
            {' '}{nvidia.models.chat.length} chat
          </p>
        )}

        <div className="field-row mt">
          <div className="field">
            <label>NVIDIA transcription model (auto = discover)</label>
            <select value={String(settings.nvidia_transcription_model)}
                    onChange={(e) =>
                      void update({ nvidia_transcription_model: e.target.value })}>
              <option value="auto">auto</option>
            </select>
          </div>
          <div className="field">
            <label>NVIDIA translation model</label>
            <select value={String(settings.nvidia_translation_model)}
                    onChange={(e) =>
                      void update({ nvidia_translation_model: e.target.value })}>
              <option value="auto">auto</option>
            </select>
          </div>
          <div className="field">
            <label>NVIDIA voice model</label>
            <select value={String(settings.nvidia_tts_model)}
                    onChange={(e) => void update({ nvidia_tts_model: e.target.value })}>
              <option value="auto">auto</option>
            </select>
          </div>
        </div>
        <p className="faint">
          "auto" resolves the best-ranked model from the live
          <code> GET /v1/models</code> catalogue — nothing is hardcoded.
          Model availability and quota are NVIDIA's to decide; the app surfaces
          rate limits and errors honestly with exponential backoff.
        </p>
      </div>

      {/* -------- offline models -------- */}
      <div className="card">
        <div className="card-head"><h2>Offline engines</h2></div>
        <div className="field-row">
          <div className="field">
            <label>ASR model (file in data/models/whisper)</label>
            <select value={String(settings.offline_asr_model)}
                    onChange={(e) =>
                      void update({ offline_asr_model: e.target.value })}>
              <option value="ggml-tiny.bin">Whisper tiny (fastest, ~75 MB)</option>
              <option value="ggml-base.bin">Whisper base (~141 MB)</option>
              <option value="ggml-small.bin">Whisper small (best, ~465 MB)</option>
            </select>
          </div>
          <div className="field">
            <label>Piper voice</label>
            <input type="text" value={String(settings.offline_tts_voice)}
                   onChange={(e) =>
                     void update({ offline_tts_voice: e.target.value })} />
          </div>
        </div>
        <p className="faint">
          Install models from the <strong>Offline Models</strong> section —
          downloads only happen when you click Download there.
        </p>
      </div>

      {/* -------- toggles by group -------- */}
      {GROUPS.map((g) => (
        <div className="card" key={g}>
          <div className="card-head"><h2>{g}</h2></div>
          {TOGGLES.filter((t) => t.group === g).map((t) => (
            <label key={String(t.key)} className="toggle-row">
              <div>
                <div className="t-label">{t.label}</div>
                <div className="t-desc">{t.desc}</div>
              </div>
              <span className="switch">
                <input type="checkbox"
                       checked={Boolean(settings[t.key as string])}
                       onChange={(e) =>
                         void update({ [t.key]: e.target.checked } as Partial<S>)} />
                <span className="track" /><span className="thumb" />
              </span>
            </label>
          ))}
          {g === 'Dubbing' && (
            <div className="field" style={{ marginTop: 12, marginBottom: 0 }}>
              <label>
                Default target language — used when Auto dubbing starts a
                pipeline without an explicit choice
              </label>
              <select
                value={String(settings.default_target_language || 'es')}
                onChange={(e) =>
                  void update({ default_target_language: e.target.value })}
                style={{ maxWidth: 320 }}
              >
                {[
                  ['es', 'Spanish'], ['en', 'English'], ['fr', 'French'],
                  ['de', 'German'], ['it', 'Italian'], ['pt', 'Portuguese'],
                  ['ru', 'Russian'], ['zh', 'Chinese'], ['ja', 'Japanese'],
                  ['hi', 'Hindi'], ['ar', 'Arabic'], ['tr', 'Turkish'],
                ].map(([c, n]) => (
                  <option key={c} value={c}>{n}</option>
                ))}
              </select>
            </div>
          )}
        </div>
      ))}

      {/* -------- playback / subtitle defaults -------- */}
      <div className="card">
        <div className="card-head"><h2>Playback defaults</h2></div>
        <div className="field-row">
          <div className="field">
            <label>Default speed — {num('playback_speed', 1)}×</label>
            <select value={String(settings.playback_speed ?? 1)}
                    onChange={(e) =>
                      void update({ playback_speed: parseFloat(e.target.value) })}>
              {[0.5, 0.75, 1, 1.25, 1.5, 1.75, 2].map((s) => (
                <option key={s} value={s}>{s}×</option>
              ))}
            </select>
          </div>
          <div className="field">
            <label>Download quality</label>
            <select value={String(settings.download_quality)}
                    onChange={(e) =>
                      void update({ download_quality: e.target.value })}>
              <option value="best">Best available</option>
              <option value="720p">720p</option>
              <option value="480p">480p</option>
              <option value="audio">Audio only (m4a)</option>
            </select>
          </div>
        </div>
      </div>

      {/* -------- storage -------- */}
      <div className="card">
        <div className="card-head"><h2>Storage</h2></div>
        <div className="field">
          <label>Media location (server-side, read-only display)</label>
          <input type="text" readOnly value={String(settings.storage_location || 'data/media')} />
        </div>
        <p className="faint">
          Videos, audio tracks, transcripts and subtitles all live under this
          directory. Delete individual files from the Media Library.
        </p>
      </div>

      <div className="card">
        <h2>Keyboard shortcuts</h2>
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr',
                      gap: 6, fontSize: 13 }}>
          {[
            ['Space / K', 'Play & pause'],
            ['← / →', 'Seek ±10s'],
            ['↑ / ↓', 'Volume'],
            ['F', 'Fullscreen'],
            ['P', 'Picture-in-picture'],
            ['M', 'Mute'],
            ['C', 'Cycle captions'],
            ['T', 'Captions on/off'],
            ['D', 'Original ↔ dubbed audio'],
            [', / .', 'Speed down / up'],
            ['0–9', 'Jump to 0%–90%'],
          ].map(([k, v]) => (
            <div key={k} className="flex">
              <span className="kbd">{k}</span>
              <span className="muted">{v}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
