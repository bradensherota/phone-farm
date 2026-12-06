export type Platform = "instagram" | "tiktok" | "x";
export type ActionKey = "ig_reel" | "ig_trial" | "ig_story" | "tt_post" | "tt_story" | "x_post";
export type JobStatus = "scheduled" | "running" | "done" | "failed" | "cancelled";

export interface Account {
  id: number;
  device_id: string;
  platform: Platform;
  handle: string;
  status: "active" | "paused" | "banned";
  story_link: string;
  notes: string;
  sort_order: number;
  reels_per_day: number; // the fill screen plans this many reels a day; "Run day" posts one per press
  trials_per_day: number;
  stories_added?: number; // answer to a status change back to active: every-account stories it took over
}

export interface Media {
  id: number;
  device_id: string;
  filename: string;
  kind: "photo" | "video";
  duration_s: number;
  size_bytes: number;
  created_at: string;
  added_at: string | null;
  albums: string;
  present: boolean;
  has_thumb: boolean;
  has_hover: boolean;
  index: number | null;
  posted_at: string | null;
  posted_on: string;
  scheduled_for: string | null;
  scheduled_on: string;
}

export interface WakeTestEvent { at: string; step: number; phase: "start" | "wake" | "sleep" | "done" | "cancel"; ok: boolean; detail: string }
export interface WakeTest { device_id: string; status: "none" | "running" | "done" | "cancelled"; steps: number[]; index: number; started_at?: string; next_at: string | null; events: WakeTestEvent[] }

export interface Device {
  id: string;
  name: string;
  model: string;
  kind: "sim" | "ios";
  routine_start: string;
  gap_min_s: number;
  gap_max_s: number;
  paused: boolean;
  parked: boolean;
  sort_order: number;
  story_album: string;
  album_sorts: Record<string, { by: "date" | "custom"; ascending: boolean }>;
  queue_album: string;
  x_album: string;
  prepare_lead_min: number;
  has_passcode: boolean;
  connected: boolean;
  connecting: boolean;
  error: string;
  busy: boolean;
  current_job_id: number | null;
  accounts: Account[];
  media_count: number;
  today: { total: number; done: number; failed: number; scheduled: number; running: number };
}

export interface PersonRow { id: number; role: "" | "owner" | "tagged" | "untagged" | "ignore"; tag: string; clips: number; faces: number[]; suggestion: { tag: string; clips: number } | null; probably_you: boolean }
export interface PeopleList { people: PersonRow[]; scan: { running: boolean; done: number; total: number; error: string; waiting: number }; accounts: { id: number; handle: string; device: string; tags_on: boolean }[] }
export interface WaitingFace { face_id: number; person_id: number; job_id: number; media_id: number; handle: string; suggestion: string; known: string[] }
export type CaptionKind = "reel" | "story";
export type CaptionStyle = "own" | "playful";  // own = the way the account has always captioned; playful = one longer, light-hearted sentence about the clip
export interface CaptionClip { media_id: number; filename: string; media_kind: "photo" | "video"; actual: string; date: string }
export interface CaptionResult { caption: string; people: number; generic: boolean; why: string; tokens_in: number; tokens_out: number; cost: number; examples: number; tags: string[]; new_people: number }

export type Stage = "open" | "pick" | "compose" | "post";
export const STAGES: Stage[] = ["open", "pick", "compose", "post"];

export interface Job {
  id: number;
  account_id: number;
  device_id: string;
  action: ActionKey;
  media_id: number | null;
  media: Media | null;
  caption: string;
  link: string;
  link_text: string;
  auto_caption: "" | "pending" | "done" | "generic";  // written by the app (see Settings → Auto captions)
  auto_note: string;
  run_date: string;
  run_at: string | null;
  sort_order: number;
  status: JobStatus;
  attempts: number;
  last_error: string;
  has_screenshot: boolean;
  group_key: string;
  group_origin_account_id: number | null;
  group_scope: "" | "phone" | "all";
  group_origin_handle: string;
  group_origin_device: string;
  origin_media_id: number | null;
  last_stage: Stage | "";
  failed_stage: Stage | "";
  locked: string;
  started_at: string | null;
  finished_at: string | null;
  dry_run_at?: string | null; // a dry run of it passed then; it is still planned, nothing was posted
  next_run: string | null;
  handle: string;
  platform: Platform;
  device_name: string;
}

export interface JobIn {
  id?: number;
  account_id: number;
  action: ActionKey;
  media_id: number | null;
  caption: string;
  link: string;
  link_text: string;
  run_date: string;
  run_at: string | null;
  all_accounts?: boolean;
  all_phones?: boolean;
}

export interface JobLog {
  id: number;
  ts: string;
  level: string;
  message: string;
}

export interface ActionMeta {
  action: ActionKey;
  platform: Platform;
  label: string;
  media: "video" | "any";
  link: boolean;
  rank: number;
}

export const ACTIONS: ActionMeta[] = [
  { action: "ig_reel", platform: "instagram", label: "Reel", media: "video", link: false, rank: 0 },
  { action: "ig_trial", platform: "instagram", label: "Trial reel", media: "video", link: false, rank: 1 },
  { action: "ig_story", platform: "instagram", label: "Story", media: "any", link: true, rank: 2 },
  { action: "tt_post", platform: "tiktok", label: "Post", media: "video", link: false, rank: 0 },
  { action: "tt_story", platform: "tiktok", label: "Story", media: "any", link: true, rank: 1 },
  { action: "x_post", platform: "x", label: "Post", media: "any", link: false, rank: 0 },
];

export function actionsFor(platform: Platform): ActionMeta[] {
  return ACTIONS.filter((a) => a.platform === platform);
}

export function actionMeta(action: ActionKey): ActionMeta {
  return ACTIONS.find((a) => a.action === action)!;
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api${path}`, {
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
    ...init,
  });
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const j = await res.json();
      msg = j.detail || JSON.stringify(j);
    } catch {}
    throw new ApiError(res.status, msg);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export const api = {
  devices: () => req<Device[]>("/devices"),
  device: (id: string) => req<Device>(`/devices/${id}`),
  patchDevice: (id: string, body: Partial<Device> & { passcode?: string }) =>
    req<Device>(`/devices/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  syncDevice: (id: string, albumsOnly = false) => req<Media[]>(`/devices/${id}/sync${albumsOnly ? "?albums_only=true" : ""}`, { method: "POST" }),
  discoverDevices: () => req<Device[]>("/devices/discover", { method: "POST" }),
  connectDevice: (id: string) => req<Device>(`/devices/${id}/connect`, { method: "POST" }),
  disconnectDevice: (id: string) => req<Device>(`/devices/${id}/disconnect`, { method: "POST" }),
  rebuildRunner: (id: string) => req<Device>(`/devices/${id}/rebuild-runner`, { method: "POST" }),
  prepareDevice: (id: string, days = 7) => req<{ album: string; added: number; pending: number; message: string }>(`/devices/${id}/prepare?days=${days}`, { method: "POST" }),
  startToday: () => req<{ device_id: string; name: string; started: number; connected: boolean; note: string; skipped?: string[]; remaining?: number }[]>(`/devices/start-today`, { method: "POST" }),
  runDay: (id: string, run_date: string) => req<{ started: number; skipped: string[]; remaining: number; resumed?: boolean }>(`/devices/${id}/run-day?run_date=${run_date}`, { method: "POST" }),
  wakeTest: (id: string) => req<WakeTest>(`/devices/${id}/wake-test`),
  startWakeTest: (id: string, steps: number[]) => req<WakeTest>(`/devices/${id}/wake-test`, { method: "POST", body: JSON.stringify({ steps }) }),
  cancelWakeTest: (id: string) => req<WakeTest>(`/devices/${id}/wake-test`, { method: "DELETE" }),
  stopDevice: (id: string) => req<{ stopped: boolean; was_busy: boolean }>(`/devices/${id}/stop`, { method: "POST" }),
  wakeDevice: (id: string) => req<{ locked: boolean }>(`/devices/${id}/wake`, { method: "POST" }),
  sleepDevice: (id: string) => req<{ locked: boolean; error?: string }>(`/devices/${id}/sleep`, { method: "POST" }),
  clearQueue: (id: string) => req<{ cleared: boolean }>(`/devices/${id}/queue/clear`, { method: "POST" }),
  deleteDevice: (id: string) => req<{ ok: true }>(`/devices/${id}`, { method: "DELETE" }),
  media: (deviceId: string) => req<Media[]>(`/devices/${deviceId}/media`),

  createAccount: (body: { device_id: string; platform: Platform; handle: string; story_link?: string }) =>
    req<Account>("/accounts", { method: "POST", body: JSON.stringify(body) }),
  patchAccount: (id: number, body: Partial<Account>) =>
    req<Account>(`/accounts/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  deleteAccount: (id: number) => req<{ ok: true }>(`/accounts/${id}`, { method: "DELETE" }),

  jobs: (params: { start?: string; end?: string; device_id?: string; status?: string }) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => v && q.set(k, v));
    return req<Job[]>(`/jobs?${q.toString()}`);
  },
  activity: (limit = 100) => req<Job[]>(`/jobs/activity?limit=${limit}`),
  upsertJobs: (body: JobIn[]) => req<Job[]>("/jobs", { method: "POST", body: JSON.stringify(body) }),
  deleteJob: (id: number) => req<{ ok: true }>(`/jobs/${id}`, { method: "DELETE" }),
  runNow: (id: number) => req<Job>(`/jobs/${id}/run-now`, { method: "POST" }),
  runStage: (id: number, stage: Stage, mode: "only" | "from") => req<Job>(`/jobs/${id}/run-stage?stage=${stage}&mode=${mode}`, { method: "POST" }),
  cancelJob: (id: number) => req<Job>(`/jobs/${id}/cancel`, { method: "POST" }),
  jobLogs: (id: number) => req<JobLog[]>(`/jobs/${id}/logs`),

  settings: () => req<Record<string, string>>("/settings"),
  putSettings: (body: Record<string, string>) => req<Record<string, string>>("/settings", { method: "PUT", body: JSON.stringify(body) }),
  applyDefaultLink: (platform: "instagram" | "tiktok") => req<{ link: string; accounts: number; pending_stories: number }>(`/settings/apply-link?platform=${platform}`, { method: "POST" }),
  captionStatus: (account_id?: number, kind: CaptionKind = "reel", style: CaptionStyle = "own") => req<{ ready: boolean; model: string; key_file: string; guide: string; examples: number; account_style: CaptionStyle }>(`/captions/status${account_id ? `?account_id=${account_id}&kind=${kind}&style=${style}` : ""}`),
  captionCandidates: (account_id: number, kind: CaptionKind, source: "new" | "past", count: number) => req<CaptionClip[]>(`/captions/candidates?account_id=${account_id}&kind=${kind}&source=${source}&count=${count}`),
  captionSuggest: (body: { account_id: number; kind: CaptionKind; media_id: number; avoid: string[]; past: boolean; style: CaptionStyle }) => req<CaptionResult>("/captions/suggest", { method: "POST", body: JSON.stringify(body) }),
  captionFeedback: (body: { account_id: number; kind: CaptionKind; media_id: number; suggested: string; verdict: "good" | "bad"; correction: string; style: CaptionStyle }) => req<{ saved: boolean }>("/captions/feedback", { method: "POST", body: JSON.stringify(body) }),
  people: () => req<PeopleList>("/people"),
  peopleScan: () => req<PeopleList>("/people/scan", { method: "POST" }),
  personAnswer: (id: number, role: PersonRow["role"], tag = "") => req<PeopleList>(`/people/${id}`, { method: "PUT", body: JSON.stringify({ role, tag }) }),
  peopleWaiting: (device_id: string, run_date: string) => req<WaitingFace[]>(`/people/waiting?device_id=${device_id}&run_date=${run_date}`),
  faceAnswer: (face_id: number, role: PersonRow["role"], tag = "") => req<{ saved: boolean }>(`/people/face/${face_id}`, { method: "PUT", body: JSON.stringify({ role, tag }) }),
  accountTags: (account_id: number, on: boolean) => req<PeopleList>("/people/tags/account", { method: "PUT", body: JSON.stringify({ account_id, on }) }),
  captionStyle: (account_id: number, style: CaptionStyle) => req<{ account_style: CaptionStyle }>("/captions/style", { method: "PUT", body: JSON.stringify({ account_id, style }) }),
  captionGuide: (account_id: number, kind: CaptionKind, text: string, style: CaptionStyle = "own") => req<{ guide: string }>("/captions/guide", { method: "PUT", body: JSON.stringify({ account_id, kind, text, style }) }),
  runner: () => req<{ enabled: boolean; busy_devices: string[]; current: Record<string, number>; version: string; license: { state: string; active: boolean; message: string; max_phones: number; trial_until: number | null } }>("/runner"),
  licenseCheckin: () => req<{ state: string; active: boolean; message: string; error?: string }>("/license/checkin", { method: "POST" }),
  updateCheck: () => req<{ installed_from_git: boolean; local: string; remote: string; behind: boolean; error: string }>("/update/check"),
  updateNow: () => req<{ started: boolean; log: string }>("/update", { method: "POST" }),
};

export interface DayStart { device_id: string; run_date: string; start: string }
export const scheduleApi = {
  get: (start: string, end: string) => req<DayStart[]>(`/schedule?start=${start}&end=${end}`),
  put: (device_id: string, run_date: string, start: string) => req<{ ok: true }>("/schedule", { method: "PUT", body: JSON.stringify({ device_id, run_date, start }) }),
};
/** 15-minute slots as HH:MM with 12-hour labels, e.g. ["07:00", "7:00 AM"] */
export const TIME_SLOTS: [string, string][] = Array.from({ length: 96 }, (_, i) => {
  const h = Math.floor(i / 4), m = (i % 4) * 15;
  const hh = String(h).padStart(2, "0"), mm = String(m).padStart(2, "0");
  const h12 = h % 12 === 0 ? 12 : h % 12;
  return [`${hh}:${mm}`, `${h12}:${mm} ${h < 12 ? "AM" : "PM"}`];
});
export const fmtHHMM = (hhmm: string) => { const [h, m] = hhmm.split(":").map(Number); const h12 = h % 12 === 0 ? 12 : h % 12; return `${h12}:${String(m).padStart(2, "0")} ${h < 12 ? "AM" : "PM"}`; };

export const thumbUrl = (m: Media | null | undefined) => (m ? `/api/media/${m.id}/thumb.jpg` : "");  // made on demand server-side
export const hoverUrl = (m: Media) => `/api/media/${m.id}/hover.mp4`;  // silent 320px clip kept on the Mac
export const HOVER_RATE = 1.5;
export const screenUrl = (deviceId: string) => `/api/devices/${deviceId}/screen.png?t=${Date.now()}`;
export const shotUrl = (jobId: number) => `/api/jobs/${jobId}/screenshot.png?t=${Date.now()}`;

// ---- date helpers (local time, no libraries) --------------------------------
export function ymd(d: Date): string {
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}
export function parseYmd(s: string): Date {
  const [y, m, d] = s.split("-").map(Number);
  return new Date(y, m - 1, d);
}
export function startOfWeek(d: Date): Date {
  const x = new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const day = (x.getDay() + 6) % 7; // Monday = 0
  x.setDate(x.getDate() - day);
  return x;
}
export function addDays(d: Date, n: number): Date {
  const x = new Date(d);
  x.setDate(x.getDate() + n);
  return x;
}
export function fmtTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  return d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}
export function fmtDateTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  return d.toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}
export function fmtDuration(s: number): string {
  if (!s) return "";
  const m = Math.floor(s / 60);
  const sec = Math.round(s % 60);
  return `${m}:${String(sec).padStart(2, "0")}`;
}
export function toLocalInput(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
}
