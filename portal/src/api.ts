// Talking to the portal's back end. Every reply is the Hub's envelope: {ok, data, say, error, ...}.

export type HubError = { code: string; message: string; fix?: string };

export type Reply<T> = {
  ok: boolean;
  data: T;
  say?: string | null;
  warnings?: string[];
  error?: HubError;
  request_id?: string;
};

export class ApiError extends Error {
  constructor(
    public status: number,
    public error: HubError,
  ) {
    super(error.message);
  }
}

async function call<T>(method: string, url: string, body?: unknown, raw?: Blob): Promise<Reply<T>> {
  const headers: Record<string, string> = {};
  if (method !== "GET") headers["X-CSH"] = "1";
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const res = await fetch(url, {
    method,
    headers,
    credentials: "same-origin",
    body: raw ?? (body !== undefined ? JSON.stringify(body) : undefined),
  });
  let payload: unknown;
  try {
    payload = await res.json();
  } catch {
    payload = null;
  }
  if (res.status === 401) {
    window.dispatchEvent(new Event("csh-signed-out"));
  }
  const p = payload as Partial<Reply<T>> & { detail?: string } | null;
  if (!res.ok || !p || p.ok === false) {
    const error: HubError = p?.error ?? {
      code: res.status === 401 ? "SIGNED_OUT" : "BACKEND_ERROR",
      message: p?.detail ?? `The portal answered ${res.status}.`,
    };
    throw new ApiError(res.status, error);
  }
  return p as Reply<T>;
}

const q = (params: Record<string, string | number | undefined | null>) => {
  const s = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "") s.set(k, String(v));
  const t = s.toString();
  return t ? `?${t}` : "";
};

// ---- shapes the pages use -----------------------------------------------------------------------

export type Me = {
  user: string;
  version: string;
  host_mode: string;
  environment: string;
  counts: { datasets: number; datasets_incomplete: number; documents: number; runs: number };
  context_empty: boolean;
  claude: "connected" | "waiting" | "not_set_up";
  tools: string[];
};

export type Dataset = {
  id: string;
  name: string;
  assay?: string | null;
  organism?: string | null;
  sample_count?: number | null;
  description?: string | null;
  sensitivity?: string;
  sensitive?: boolean;
  card_complete?: boolean;
  added?: string;
  shared?: boolean;
  [k: string]: unknown;
};

export type RunRow = {
  run_id: string;
  pipeline: string;
  project?: string | null;
  dataset_id?: string | null;
  state: string;
  started?: string | null;
};

export type Step = {
  step: string;
  name: string;
  state: string;
  message?: string | null;
  jobs_done: number;
  jobs_running: number;
  jobs_failed: number;
};

export type RunStatus = {
  run_id: string;
  pipeline?: string;
  dataset_id?: string | null;
  state: string;
  steps: Step[];
  jobs: { done: number; running: number; failed: number };
  started?: string | null;
  elapsed?: string | null;
};

export type Doc = { id: string; name: string; type: string; size: number; updated: string };
export type Folder = { name: string; path: string };
export type Check = { name: string; ok: boolean; detail: string };
export type Claude = {
  state: "connected" | "waiting" | "not_set_up";
  last_used: string | null;
  last_used_ago: string | null;
  set_up: string | null;
  set_up_ago: string | null;
  laptop: "mac" | "windows" | null;
  connector: string;
  launcher_command: string;
  host: string;
  desktop_json: string;
  claude_code_laptop: string;
  preference: string;
  preference_where: string;
  notice: string;
};
export type ClusterClaude = {
  state: "set_up" | "update" | "not_set_up" | "unreadable";
  config: string;
  last_used: string | null;
  last_used_ago: string | null;
};
export type ClusterSetup = {
  changed: boolean;
  config: string;
  backup: string | null;
  removed: string[];
  instruction_added: boolean;
  connector: string;
  status: ClusterClaude;
};
export type Event = {
  time: string;
  what: string;
  channel: string;
  outcome: string;
  error?: string | null;
  args: Record<string, unknown>;
};

export const api = {
  session: (ticket: string) => call<{ signed_in: boolean }>("POST", "/api/session", { ticket }),
  sessionState: () => call<{ signed_in: boolean }>("GET", "/api/session"),
  me: () => call<Me>("GET", "/api/me"),

  context: () => call<{ text: string; version: string }>("GET", "/api/context"),
  saveContext: (text: string, version: string) =>
    call<{ version: string; kept: string | null }>("PUT", "/api/context", { text, version }),
  docs: () => call<{ documents: Doc[]; total: number; types: string[] }>("GET", "/api/docs"),
  readDoc: (id: string, offset = 0) =>
    call<{ id: string; title: string; text: string; next_offset: number | null }>("GET", `/api/docs/read${q({ id, offset })}`),
  upload: (file: File) =>
    call<{ id: string; name: string }>("PUT", `/api/docs/upload${q({ name: file.name })}`, undefined, file),

  kbSearch: (query: string) => call<{ results: Hit[] }>("GET", `/api/knowledge/search${q({ q: query })}`),
  kbRead: (id: string, offset = 0) =>
    call<{ id: string; title: string; text: string; next_offset: number | null }>("GET", `/api/knowledge/read${q({ id, offset })}`),
  cores: (core?: string) => call<{ cores: CoreInfo[]; total: number }>("GET", `/api/knowledge/cores${q({ core })}`),
  mySearch: (query: string) => call<{ results: Hit[] }>("GET", `/api/docs/search${q({ q: query })}`),

  datasets: () => call<{ datasets: Dataset[]; total: number }>("GET", "/api/datasets"),
  dataset: (id: string) => call<DatasetInfo>("GET", `/api/dataset${q({ id })}`),
  preview: (id: string, what: string, file?: string) =>
    call<Record<string, unknown>>("GET", `/api/dataset/preview${q({ id, what, file })}`),
  register: (folder: string, fields: Record<string, unknown>) =>
    call<{ card: Dataset; missing: string[] }>("POST", "/api/datasets", { folder, fields }),
  updateDataset: (id: string, fields: Record<string, unknown>) =>
    call<{ card: Dataset; missing: string[]; version: string }>("PATCH", "/api/dataset", { id, fields }),
  folders: (path?: string) =>
    call<{ path: string | null; parent: string | null; folders: Folder[]; more?: boolean; registered_as?: string | null }>(
      "GET",
      `/api/folders${q({ path })}`,
    ),

  runs: () => call<{ runs: RunRow[]; total: number }>("GET", "/api/runs"),
  run: (id: string) => call<RunStatus>("GET", `/api/run${q({ id })}`),
  logs: (id: string, step?: string, lines = 120) =>
    call<{ run_id: string; logs: LogFile[] }>("GET", `/api/run/logs${q({ id, step, lines })}`),
  pipelines: () => call<{ pipelines: Pipeline[] }>("GET", "/api/pipelines"),

  activity: () => call<{ events: Event[] }>("GET", "/api/activity"),
  connection: () => call<{ checks: Check[]; claude: Claude; cluster: ClusterClaude; checked: string }>("GET", "/api/connection"),
  setupCluster: () => call<ClusterSetup>("POST", "/api/connection/cluster", {}),
  app: (run_id?: string) =>
    call<{ link: string; started_now: boolean; command: string; launcher: string }>("GET", `/api/app${q({ run_id })}`),
};

export type LogFile = {
  file: string;
  slurm_job?: string | null;
  step?: string | null;
  sample?: string | null;
  lines: string[];
};

export type DatasetInfo = {
  card: Dataset;
  missing: string[];
  files: Record<string, unknown>;
  pipelines: { id: string; name?: string; why?: string }[];
  runs: { run_id: string; pipeline?: string; started?: string }[];
};

export type Hit = { id: string; title: string; section?: string | null; snippet?: string; source?: string };
export type Pipeline = {
  id: string;
  name?: string;
  assay?: string | string[];
  organisms?: string[];
  scope?: string;
  description?: string;
  [k: string]: unknown;
};

export type CoreInfo = {
  id: string;
  name: string;
  services?: string;
  website?: string | null;
  contacts?: { name?: string; email?: string; role?: string }[];
  on_hub?: boolean;
  shared_pages?: number;
  services_detail?: string;
  pages?: { id: string; title: string; updated?: string }[];
  note?: string;
};
