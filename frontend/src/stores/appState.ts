// Shared app state: settings, jobs (SSE), toasts — via lightweight hooks.
import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../api/client';
import type { Job, Settings } from '../api/client';

// ---------------------------------------------------------------------------
// Settings store (persisted backend-side; mirrored here for fast UI)
// ---------------------------------------------------------------------------
let cachedSettings: Settings | null = null;
const settingsListeners = new Set<(s: Settings) => void>();

export function useSettings() {
  const [settings, setSettings] = useState<Settings | null>(cachedSettings);

  useEffect(() => {
    let alive = true;
    if (!cachedSettings) {
      api.getSettings().then(({ settings: s }) => {
        cachedSettings = s;
        if (alive) setSettings(s);
        settingsListeners.forEach((fn) => fn(s));
      }).catch(console.error);
    }
    const fn = (s: Settings) => alive && setSettings(s);
    settingsListeners.add(fn);
    return () => { alive = false; settingsListeners.delete(fn); };
  }, []);

  const update = useCallback(async (patch: Partial<Settings>) => {
    const { settings: merged } = await api.putSettings(patch);
    cachedSettings = merged;
    settingsListeners.forEach((fn) => fn(merged));
    setSettings(merged);
    return merged;
  }, []);

  return { settings, update, ready: settings !== null };
}

// ---------------------------------------------------------------------------
// Live jobs via SSE
// ---------------------------------------------------------------------------
export function useJobs() {
  const [jobs, setJobs] = useState<Record<string, Job>>({});
  const esRef = useRef<EventSource | null>(null);

  useEffect(() => {
    const es = new EventSource('/api/events');
    esRef.current = es;
    es.onmessage = (ev) => {
      try {
        const data = JSON.parse(ev.data);
        const list: Job[] = data.jobs || [];
        setJobs((prev) => {
          const next = { ...prev };
          for (const j of list) next[j.id] = j;
          return next;
        });
      } catch { /* malformed event */ }
    };
    es.onerror = () => {
      // EventSource retries automatically; nothing to do
    };
    // initial pull
    api.listJobs().then(({ jobs: list }) => {
      setJobs((prev) => {
        const next = { ...prev };
        for (const j of list) next[j.id] = j;
        return next;
      });
    }).catch(() => undefined);
    return () => es.close();
  }, []);

  const byType = useCallback(
    (type: string) => Object.values(jobs).filter((j) => j.type === type),
    [jobs],
  );

  const running = Object.values(jobs).filter(
    (j) => j.state === 'running' || j.state === 'queued' || j.state === 'paused');

  return { jobs: Object.values(jobs), byType, running, map: jobs };
}

// ---------------------------------------------------------------------------
// Toasts
// ---------------------------------------------------------------------------
export interface Toast { id: number; text: string; kind: 'info' | 'error' | 'success' }
let toastId = 0;
const toastListeners = new Set<(t: Toast) => void>();

export function pushToast(text: string, kind: Toast['kind'] = 'info') {
  const t = { id: ++toastId, text, kind };
  toastListeners.forEach((fn) => fn(t));
}

export function useToasts() {
  const [toasts, setToasts] = useState<Toast[]>([]);
  useEffect(() => {
    const fn = (t: Toast) => {
      setToasts((prev) => [...prev, t]);
      setTimeout(() => {
        setToasts((prev) => prev.filter((x) => x.id !== t.id));
      }, t.kind === 'error' ? 7000 : 4200);
    };
    toastListeners.add(fn);
    return () => { toastListeners.delete(fn); };
  }, []);
  return toasts;
}

// ---------------------------------------------------------------------------
// Formatting helpers
// ---------------------------------------------------------------------------
export function fmtBytes(n: number): string {
  if (!n) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  let v = n;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${v.toFixed(v >= 100 || i === 0 ? 0 : 1)} ${units[i]}`;
}

export function fmtDuration(sec: number | null | undefined): string {
  if (sec == null || isNaN(sec)) return '–';
  const s = Math.floor(sec % 60);
  const m = Math.floor((sec / 60) % 60);
  const h = Math.floor(sec / 3600);
  const pad = (x: number) => String(x).padStart(2, '0');
  return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`;
}

export function fmtEta(sec: number): string {
  if (!sec || sec <= 0) return '–';
  if (sec < 60) return `${Math.round(sec)}s`;
  if (sec < 3600) return `${Math.floor(sec / 60)}m ${Math.round(sec % 60)}s`;
  return `${Math.floor(sec / 3600)}h ${Math.floor((sec % 3600) / 60)}m`;
}

export function timeAgo(ts: number): string {
  const d = Date.now() / 1000 - ts;
  if (d < 60) return 'just now';
  if (d < 3600) return `${Math.floor(d / 60)}m ago`;
  if (d < 86400) return `${Math.floor(d / 3600)}h ago`;
  return `${Math.floor(d / 86400)}d ago`;
}
