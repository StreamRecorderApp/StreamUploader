import { invoke } from "@tauri-apps/api/core";

export type EngineInfo = {
  base_url: string;
  data_dir: string;
  token: string;
  error: string | null;
};

export type CurrentUpload = {
  path: string;
  path_full: string;
  target: string;
  label: string;
  title: string;
  model: string;
  size_bytes: number;
  percent: number;
  stage: string;
  speed: number;
  eta: number | null;
  started_at: number;
};

export type VideoStats = {
  total: number;
  active: number;
  uploading: number;
  error: number;
  done: number;
  skipped: number;
};

export type Status = {
  running: boolean;
  data_dir: string;
  watch_dir: string;
  uploaded_dir: string;
  failed_dir: string;
  dry_run: boolean;
  targets: string[];
  queue: Record<string, number>;
  videos: VideoStats;
  paused: boolean;
  pause_reason: string;
  cancel_requested: boolean;
  current: CurrentUpload | null;
};

export type EngineConfig = {
  paths: { watch_dir: string; uploaded_dir: string; failed_dir: string };
  settings: Record<string, unknown>;
  naming: { strip_time: boolean; prefix_folder: boolean; aliases: Record<string, string> };
  platforms: Record<string, Record<string, unknown>>;
};

export type VideoTarget = {
  path: string;
  target: string;
  status: string;
  attempts: number;
  last_error: string | null;
  url: string | null;
};

export type VideoItem = {
  path: string;
  id: number;
  model: string;
  platform: string;
  recorded_at: string;
  size_bytes: number;
  counts: {
    total: number;
    done: number;
    error: number;
    pending: number;
    uploading: number;
    skipped: number;
  };
  state: string;
  targets: VideoTarget[];
  updated_at: string;
  done_at: string | null;
};

export type VideosPage = {
  videos: VideoItem[];
  total: number;
  offset: number;
  limit: number;
  stats: VideoStats;
};

export type Report = {
  days: number;
  daily: Array<{ day: string; done: number; bytes: number }>;
  platforms: Array<{ target: string; done: number; error: number; pending: number; bytes: number }>;
  totals: {
    done: number;
    error: number;
    pending: number;
    uploading: number;
    bytes: number;
    videos: number;
    week: number;
  };
};

export type ControlSnapshot = {
  paused: boolean;
  pause_reason: string;
  cancel_requested: boolean;
  current: CurrentUpload | null;
};

export type PlatformInfo = {
  id: string;
  label: string;
  enabled: boolean;
  ready: boolean;
  available: boolean;
  reason: string;
};

let cached: EngineInfo | null = null;

export async function engineInfo(force = false): Promise<EngineInfo> {
  if (!cached || force) {
    cached = await invoke<EngineInfo>("engine_info");
  }
  return cached;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const info = await engineInfo();
  const response = await fetch(`${info.base_url}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      "X-SU-Token": info.token,
      ...(init.headers ?? {}),
    },
  });
  if (!response.ok) {
    throw new Error(`${response.status}: ${await response.text()}`);
  }
  return (await response.json()) as T;
}

export const api = {
  status: () => request<Status>("/api/status"),
  config: () => request<EngineConfig>("/api/config"),
  updateConfig: (data: Partial<EngineConfig>) =>
    request<EngineConfig>("/api/config", { method: "POST", body: JSON.stringify(data) }),
  platforms: () => request<PlatformInfo[]>("/api/platforms"),
  videos: (params: { status?: string; q?: string; limit?: number; offset?: number } = {}) => {
    const query = new URLSearchParams();
    if (params.status) query.set("status", params.status);
    if (params.q) query.set("q", params.q);
    if (params.limit !== undefined) query.set("limit", String(params.limit));
    if (params.offset !== undefined) query.set("offset", String(params.offset));
    const suffix = query.toString();
    return request<VideosPage>(`/api/videos${suffix ? `?${suffix}` : ""}`);
  },
  retryVideo: (path: string) =>
    request<{ ok: boolean; updated: number }>("/api/videos/retry", {
      method: "POST",
      body: JSON.stringify({ path }),
    }),
  skipVideo: (path: string) =>
    request<{ ok: boolean; updated: number }>("/api/videos/skip", {
      method: "POST",
      body: JSON.stringify({ path }),
    }),
  clearHistory: () =>
    request<{ ok: boolean; removed: number }>("/api/history/clear", { method: "POST" }),
  report: (days = 30) => request<Report>(`/api/report?days=${days}`),
  cancel: () => request<ControlSnapshot>("/api/control/cancel", { method: "POST" }),
  resume: () => request<ControlSnapshot>("/api/control/resume", { method: "POST" }),
  logs: (n = 200) => request<string[]>(`/api/logs?n=${n}`),
  openBrowser: (platform: string) =>
    request<{ platform: string; url: string }>("/api/browser/open", {
      method: "POST",
      body: JSON.stringify({ platform }),
    }),
  restartEngine: () => invoke<void>("restart_engine"),
  quit: () => invoke<void>("quit"),
};
