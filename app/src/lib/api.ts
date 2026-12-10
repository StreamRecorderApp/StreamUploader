import { invoke } from "@tauri-apps/api/core";

export type EngineInfo = {
  base_url: string;
  data_dir: string;
  token: string;
  error: string | null;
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
};

export type EngineConfig = {
  paths: { watch_dir: string; uploaded_dir: string; failed_dir: string };
  settings: Record<string, unknown>;
  naming: { strip_time: boolean; prefix_folder: boolean; aliases: Record<string, string> };
  platforms: Record<string, Record<string, unknown>>;
};

export type QueueItem = {
  id: number;
  path: string;
  target: string;
  model: string;
  platform: string;
  recorded_at: string;
  status: string;
  attempts: number;
  last_error: string | null;
  url: string | null;
  created_at: string;
  updated_at: string;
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
  queue: (status?: string) =>
    request<QueueItem[]>(`/api/queue${status ? `?status=${status}` : ""}`),
  retry: (id: number) => request<{ ok: boolean }>(`/api/queue/${id}/retry`, { method: "POST" }),
  skip: (id: number) => request<{ ok: boolean }>(`/api/queue/${id}/skip`, { method: "POST" }),
  logs: (n = 200) => request<string[]>(`/api/logs?n=${n}`),
  openBrowser: (platform: string) =>
    request<{ platform: string; url: string }>("/api/browser/open", {
      method: "POST",
      body: JSON.stringify({ platform }),
    }),
  restartEngine: () => invoke<void>("restart_engine"),
  quit: () => invoke<void>("quit"),
};
