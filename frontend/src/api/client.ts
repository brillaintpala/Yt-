// Typed API client for the YTDub backend. All calls hit the same origin
// (the backend serves the built SPA), so no CORS or absolute URLs needed.

export interface Settings {
  [key: string]: unknown;
  auto_transcription: boolean;
  auto_translation: boolean;
  ai_voice_generation: boolean;
  auto_dubbing: boolean;
  auto_language_detection: boolean;
  auto_subtitle_sync: boolean;
  original_audio: boolean;
  dubbed_audio: boolean;
  background_preservation: boolean;
  original_captions: boolean;
  translated_captions: boolean;
  dual_captions: boolean;
  auto_download: boolean;
  auto_play_after_download: boolean;
  save_transcript: boolean;
  save_dubbed_audio: boolean;
  save_translated_subtitles: boolean;
  processing_mode: 'online' | 'offline' | 'hybrid';
  default_target_language: string;
  offline_processing: boolean;
  transcription_provider: string;
  translation_provider: string;
  tts_provider: string;
  nvidia_transcription_model: string;
  nvidia_translation_model: string;
  nvidia_tts_model: string;
  offline_asr_model: string;
  offline_tts_voice: string;
  playback_speed: number;
  resume_playback: boolean;
  subtitle_font: string;
  subtitle_font_size: number;
  subtitle_text_color: string;
  subtitle_background_opacity: number;
  subtitle_position: 'bottom' | 'top' | 'middle';
  subtitle_timing_offset_ms: number;
  subtitle_max_width: number;
  download_quality: string;
  storage_location: string;
}

export interface VideoInfo {
  id: string;
  title: string;
  duration: number;
  thumbnail: string;
  uploader: string;
  webpage_url: string;
  extractor: string;
  language: string | null;
  audio_languages: string[];
  subtitle_languages: string[];
  formats: Array<{
    format_id: string;
    ext: string;
    height: number | null;
    width: number | null;
    filesize: number | null;
    vcodec: string | null;
    acodec: string | null;
    has_video: boolean;
    has_audio: boolean;
    note: string;
  }>;
  is_youtube: boolean;
}

export interface Job {
  id: string;
  type: 'download' | 'dubbing' | 'model_download';
  library_id: string | null;
  state: string;
  progress: number;
  message: string;
  speed: number;
  eta: number;
  total_bytes: number;
  downloaded_bytes: number;
  error: string | null;
  payload: Record<string, unknown>;
  created_at?: number;
  updated_at?: number;
}

export interface LibraryFile {
  kind: string;
  path: string;
  size: number;
}

export interface LibraryItem {
  id: string;
  source_url: string | null;
  title: string | null;
  duration: number | null;
  thumbnail_path: string | null;
  video_path: string | null;
  source_language: string | null;
  target_language: string | null;
  download_status: string;
  dubbing_status: string;
  offline_available: number;
  created_at: number;
  files: LibraryFile[];
  video_url: string | null;
  thumbnail_url: string | null;
  audio_urls: Record<string, string>;
  subtitle_urls: Record<string, string>;
  transcript_original: Segment[] | null;
  transcript_translated: Segment[] | null;
}

export interface Segment {
  start: number;
  end: number;
  text: string;
  source_text?: string;
}

export interface ModelInfo {
  id: string;
  kind: 'asr' | 'tts' | 'translation';
  name: string;
  size_bytes: number;
  installed: boolean;
  path: string | null;
  actual_size: number;
  verified: boolean | null;
  extra: Record<string, unknown>;
  sources: string[];
}

export interface SystemInfo {
  ffmpeg: string;
  storage: {
    disk_total: number;
    disk_free: number;
    disk_used: number;
    models_bytes: number;
    cpu_percent: number;
    memory: { total: number; available: number; percent: number };
  };
  engines: Record<string, { available: boolean; error?: string }>;
  media_root: string;
}

export interface NvidiaStatus {
  configured: boolean;
  key_masked: string | null;
  base_url: string;
  stats: {
    calls: number;
    errors: number;
    rate_limits: number;
    cache_hits: number;
    avg_latency_ms: number;
    last_latency_ms: number | null;
    last_error: string | null;
    last_call_at: number | null;
  };
  providers: Array<{ name: string; label: string; capabilities: string[]; configured: boolean }>;
  models?: { total: number; asr: string[]; tts: string[]; chat: string[] };
  discovery_ok?: boolean;
  discovery_error?: string;
}

export interface DubResult {
  job_id: string;
  library_id: string;
}

class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...init,
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = body.detail || JSON.stringify(body);
    } catch {
      /* non-json error body */
    }
    throw new ApiError(res.status, detail);
  }
  return res.json() as Promise<T>;
}

export const api = {
  // settings
  getSettings: () => req<{ settings: Settings }>('/api/settings'),
  putSettings: (settings: Partial<Settings>) =>
    req<{ settings: Settings }>('/api/settings', {
      method: 'PUT',
      body: JSON.stringify({ settings }),
    }),

  // nvidia
  nvidiaStatus: () => req<NvidiaStatus>('/api/nvidia/status'),
  setNvidiaKey: (key: string) =>
    req<{ configured: boolean; key_masked: string }>('/api/nvidia/key', {
      method: 'POST',
      body: JSON.stringify({ key }),
    }),
  clearNvidiaKey: () =>
    req<{ configured: boolean }>('/api/nvidia/key', { method: 'DELETE' }),
  nvidiaModels: (force = false) =>
    req<{ models: Array<{ id: string; owned_by: string }>; count: number }>(
      `/api/nvidia/models?force=${force}`),

  // video info
  videoInfo: (url: string) =>
    req<VideoInfo>('/api/videos/info', {
      method: 'POST',
      body: JSON.stringify({ url }),
    }),

  // downloads
  startDownload: (url: string, opts?: {
    library_id?: string; filename?: string; quality?: string;
  }) =>
    req<{ job_id: string; library_id: string }>('/api/downloads', {
      method: 'POST',
      body: JSON.stringify({ url, ...opts }),
    }),
  listDownloads: () => req<{ jobs: Job[] }>('/api/downloads'),
  pauseDownload: (id: string) =>
    req(`/api/downloads/${id}/pause`, { method: 'POST' }),
  resumeDownload: (id: string) =>
    req(`/api/downloads/${id}/resume`, { method: 'POST' }),
  cancelDownload: (id: string) =>
    req(`/api/downloads/${id}/cancel`, { method: 'POST' }),

  // library
  listLibrary: () => req<{ items: LibraryItem[] }>('/api/library'),
  getLibraryItem: (id: string) => req<LibraryItem>(`/api/library/${id}`),
  deleteLibraryFile: (id: string, kind: string) =>
    req(`/api/library/${id}/files/${kind}`, { method: 'DELETE' }),
  deleteLibraryItem: (id: string) =>
    req(`/api/library/${id}`, { method: 'DELETE' }),
  putTranscript: (id: string, kind: 'original' | 'translated', segments: Segment[]) =>
    req(`/api/library/${id}/transcript`, {
      method: 'PUT',
      body: JSON.stringify({ kind, segments }),
    }),

  // dubbing
  startDubbing: (body: {
    url?: string; library_id?: string;
    target_language: string; source_language?: string;
  }) =>
    req<DubResult>('/api/dubbing', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  listDubbing: () => req<{ jobs: Job[] }>('/api/dubbing'),

  // models
  listModels: () =>
    req<{
      models: ModelInfo[];
      storage: SystemInfo['storage'];
      engines: SystemInfo['engines'];
      argos_pairs: Array<{ from: string; to: string; name: string }>;
      piper_voices: Array<{ id: string; name: string; size_bytes: number; language: string }>;
    }>('/api/models'),
  downloadModel: (id: string) =>
    req<{ job_id: string }>(`/api/models/${id}/download`, { method: 'POST' }),
  modelDownloadStatus: (jobId: string) =>
    req<{ state: string; progress: number; speed: number; message: string; error: string | null }>(
      `/api/models/downloads/${jobId}`),
  cancelModelDownload: (jobId: string) =>
    req(`/api/models/downloads/${jobId}/cancel`, { method: 'POST' }),
  removeModel: (id: string) => req(`/api/models/${id}`, { method: 'DELETE' }),

  // subtitles
  renderSubtitles: (format: 'srt' | 'vtt', segments: Segment[], offsetMs = 0) =>
    req<{ content: string; format: string }>('/api/subtitles/render', {
      method: 'POST',
      body: JSON.stringify({ format, segments, offset_ms: offsetMs }),
    }),

  // jobs / system
  listJobs: (type?: string) =>
    req<{ jobs: Job[] }>(`/api/jobs${type ? `?type=${type}` : ''}`),
  getJob: (id: string) => req<Job>(`/api/jobs/${id}`),
  systemInfo: () => req<SystemInfo>('/api/system'),
};

export { ApiError };
