import { useEffect, useRef, useState } from 'react';
import Home from './pages/Home';
import Dub from './pages/Dub';
import Downloads from './pages/Downloads';
import Library from './pages/Library';
import Models from './pages/Models';
import SettingsPage from './pages/Settings';
import { useJobs, useSettings, useToasts } from './stores/appState';
import './styles/global.css';

type Page = 'home' | 'dub' | 'downloads' | 'library' | 'models' | 'settings';

const NAV: Array<{ id: Page; icon: string; label: string }> = [
  { id: 'home', icon: '🏠', label: 'Home' },
  { id: 'dub', icon: '🎬', label: 'Dub Video' },
  { id: 'downloads', icon: '⬇️', label: 'Downloads' },
  { id: 'library', icon: '🗄️', label: 'Media Library' },
  { id: 'models', icon: '🧠', label: 'Offline Models' },
  { id: 'settings', icon: '⚙️', label: 'Settings' },
];

function parseHash(): { page: Page; params: Record<string, string> } {
  const raw = window.location.hash.replace(/^#/, '');
  const [page, qs] = raw.split('?');
  const params: Record<string, string> = {};
  if (qs) {
    for (const pair of qs.split('&')) {
      const [k, v] = pair.split('=');
      params[decodeURIComponent(k)] = decodeURIComponent(v || '');
    }
  }
  const valid: Page[] = ['home', 'dub', 'downloads', 'library', 'models', 'settings'];
  return {
    page: (valid as string[]).includes(page) ? (page as Page) : 'home',
    params,
  };
}

export default function App() {
  const [{ page, params }, setRoute] = useState(parseHash);
  const { ready, settings } = useSettings();
  const { running, map } = useJobs();
  const toasts = useToasts();
  const seenDone = useRef<Set<string>>(new Set());

  // auto_play_after_download: open the player when a download finishes
  // during this session (jobs completed before startup are ignored via
  // the session-start timestamp, so no race with async job/settings load)
  const sessionStart = useRef(Date.now() / 1000 - 5);
  useEffect(() => {
    if (!settings?.auto_play_after_download) return;
    for (const j of Object.values(map)) {
      if (j.type !== 'download' || j.state !== 'done') continue;
      if (seenDone.current.has(j.id)) continue;
      seenDone.current.add(j.id);
      const finishedAt = j.updated_at ?? j.created_at ?? 0;
      if (finishedAt >= sessionStart.current && j.library_id && page !== 'dub') {
        navigate('dub', { id: j.library_id });
        break; // one navigation per sweep
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map, settings?.auto_play_after_download]);

  useEffect(() => {
    const onHash = () => setRoute(parseHash());
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  const navigate = (p: string, prm?: Record<string, string>) => {
    let hash = `#${p}`;
    if (prm && Object.keys(prm).length) {
      hash += '?' + Object.entries(prm)
        .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`)
        .join('&');
    }
    if (window.location.hash === hash) setRoute(parseHash());
    else window.location.hash = hash;
  };

  const activeJobs = running.length;

  return (
    <div className="app">
      <aside className="sidebar">
        <div className="brand">
          <span className="logo">Y</span>
          YTDub Studio
        </div>
        {NAV.map((n) => (
          <button key={n.id}
                  className={`nav-item ${page === n.id ? 'active' : ''}`}
                  onClick={() => navigate(n.id)}>
            <span className="icon">{n.icon}</span>
            {n.label}
          </button>
        ))}
        <div className="spacer" />
        <div className="status-chip">
          <div className="row">
            <span><span className={`dot ${activeJobs ? 'on' : 'off'}`} />
              {activeJobs ? `${activeJobs} job${activeJobs > 1 ? 's' : ''} running`
                          : 'idle'}</span>
          </div>
          <div className="row">
            <span className="faint">Local companion · port 8765</span>
          </div>
        </div>
      </aside>

      <main className={`main ${page === 'dub' ? 'with-player' : ''}`}>
        {!ready ? (
          <div className="empty"><p>Loading…</p></div>
        ) : page === 'home' ? <Home onNavigate={navigate} />
          : page === 'dub' ? <Dub libraryId={params.id} url={params.url} />
          : page === 'downloads' ? <Downloads onNavigate={navigate} />
          : page === 'library' ? <Library onNavigate={navigate} />
          : page === 'models' ? <Models />
          : <SettingsPage />}
      </main>

      <div className="toasts">
        {toasts.map((t) => (
          <div key={t.id} className={`toast ${t.kind}`}>{t.text}</div>
        ))}
      </div>
    </div>
  );
}
