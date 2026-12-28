import { workspaceId } from "./workspace-key";
import type { QueuedCommand } from "./idb";

export const API_URL = process.env.NEXT_PUBLIC_BACKEND_URL ?? "";

export interface LivePack {
  id: string;
  version: string;
  title: string;
  synthetic: boolean;
  steps: Array<{ id: string; order: number; title: string; instruction: string; instructionHi?: string; evidenceRequired?: Array<{type:string;label:string;min:number}>; fieldIds: string[]; mandatory: boolean }>;
  fields: Array<{ id: string; label: string; type: string; sourceKind?:string; unit?: string; stepId: string; required: boolean; enumOptions?: string[] | null }>;
}

export interface LiveTask {
  priority?: string; site?: string; dueAt?: string | null;
  id: string;
  code: string;
  title: string;
  packId: string;
  packVersion: string;
  state: string;
  currentStepId: string;
  stepStatus: Record<string, string>;
  version: number;
  synthetic: boolean;
  fields: Record<string, { fieldId: string; value: string | number | boolean | null; unit?: string; state: string; confidence?:number|null; derivedFrom?:string[]; evidenceId?: string }>;
  evidence: Array<{ id: string; stepId: string; type: string; label: string; mime?: string | null; quality: string; status: string; providerStatus?: string | null; supersededBy?: string; dataUrl?: string; transcript?: string; extracted?: Array<{ fieldId: string; value: string | number; confidence: number | null }> }>;
  calculations?: Array<{ id: string; label: string; value: number | null }>;
  conflicts: Array<{ id: string; fieldId: string; resolved: boolean; values: Array<{ value: string | number; evidenceId: string; candidateId: string }> }>;
  escalations: Array<{ id: string; workerRequest: string; status: string }>;
  messages: Array<{ id: string; role: string; text: string; stepId?: string; kind?: string;
                    meta?: { extracted?: Array<{ fieldId: string }>; character?: string; replyService?: string } | null }>;
  readyForReview?: boolean;
  correction?: {stepId:string;changed:boolean;resolved:boolean} | null;
  managerName?: string;
  reviewer: { remarks?:string; name?: string; conclusion?: string; signedAt?: string };
  validation: Array<{ ruleId: string; result: string; reason: string; stepId?: string }>;
}

export const SIGNED_OUT = "Your sign-in has expired.";

/** Server answers in words a worker can act on. Codes stay on ApiError.detail. */
function explain(status: number, detail: unknown): string {
  if (status === 401) return SIGNED_OUT;
  if (typeof detail === "string" && detail) return detail;
  const known = detail as { code?: string; rules?: Array<{ result: string; reason: string }> } | null;
  if (known?.code === "stale_task") return "This task was changed somewhere else. Check the latest version, then try again.";
  const reasons = known?.rules?.filter(r => r.result === "fail").map(r => r.reason);
  if (reasons?.length) return [...new Set(reasons)].join(". ");
  if (status === 422) return "Some details were not accepted. Check them and try again.";
  return "The server could not finish this. Please try again in a minute.";
}

export class ApiError extends Error {
  constructor(public status: number, public detail: unknown) {
    super(explain(status, detail));
  }
}

export const isStale = (e: unknown) =>
  e instanceof ApiError && (e.detail as { code?: string } | null)?.code === "stale_task";

/** The request may never have arrived, or only its reply was lost: a dropped line, or a server still waking up. */
export function isInterrupted(e: unknown): boolean {
  if (e instanceof ApiError) return [502, 503, 504].includes(e.status) && e.detail === null;
  return e instanceof TypeError || (e instanceof Error && e.name === "TimeoutError");
}

const pause = (ms: number) => new Promise(done => setTimeout(done, ms));

/** Safe for changes too: they carry an idempotency key, so the server applies a repeat only once. */
export async function retryOnce<T>(run: () => Promise<T>): Promise<T> {
  try { return await run(); }
  catch (e) {
    if (!isInterrupted(e) || !navigator.onLine) throw e;
    await pause(1500);
    return run();
  }
}

/** A sleeping server can take a minute to start. Keep trying instead of failing on the first answer. */
export async function whileWaking<T>(run: () => Promise<T>, limit = 90_000): Promise<T> {
  for (const until = Date.now() + limit; ;) {
    try { return await run(); }
    catch (e) {
      if (!isInterrupted(e) || !navigator.onLine || Date.now() > until) throw e;
      await pause(4000);
    }
  }
}

export function configured(): boolean {
  return !!API_URL;
}

// Share only an in-flight request. Never retain a bearer token across logout.
let pendingToken: Promise<string> | undefined;
function token(): Promise<string> {
  return pendingToken ??= fetchToken().finally(() => { pendingToken = undefined; });
}

async function fetchToken(): Promise<string> {
  const response = await fetch("/api/backend-token", { cache: "no-store", signal: AbortSignal.timeout(30000), headers: { "x-workspace": workspaceId } });
  if (!response.ok) {
    const reply = await response.json().catch(() => null) as { error?: string } | null;
    throw new ApiError(response.status, reply?.error ?? null);
  }
  const data = await response.json() as { token: string };
  return data.token;
}

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("Authorization", `Bearer ${await token()}`);
  const response = await fetch(`${API_URL}${path}`, { ...init, headers, cache: "no-store", signal: init.signal ?? AbortSignal.timeout(60000) });
  if (!response.ok) {
    // No JSON means a gateway answered for a server that is not up.
    let detail: unknown = null;
    try { detail = (await response.json()).detail ?? null; } catch { /* handled by explain() */ }
    throw new ApiError(response.status, detail);
  }
  return response.json() as Promise<T>;
}

export async function mutate(task: LiveTask, path: string, body?: Record<string, unknown>,
                             id = crypto.randomUUID()): Promise<LiveTask> {
  return request<LiveTask>(`/api/v1/tasks/${task.id}${path}`, {
    method: "POST", headers: { "Content-Type": "application/json", "Idempotency-Key": id,
                                "If-Match": String(task.version) },
    body: JSON.stringify(body ?? {}),
  });
}

export async function upload(task: LiveTask, stepId: string, type: string, label: string,
                             file: Blob, name: string, id = crypto.randomUUID(), supersedes?: string): Promise<LiveTask> {
  const form = new FormData();
  form.append("step_id", stepId);
  form.append("type", type);
  form.append("label", label);
  form.append("file", file, name);
  if (supersedes) form.append("supersedes", supersedes);
  return request<LiveTask>(`/api/v1/tasks/${task.id}/evidence`, {
    method: "POST", headers: { "Idempotency-Key": id, "If-Match": String(task.version) }, body: form,
  });
}

/** Add a file. A change made elsewhere does not make it wrong while its step is still open, so it goes on the latest version. */
export async function attachFile(task: LiveTask, u: NonNullable<QueuedCommand["upload"]>, id: string): Promise<LiveTask> {
  const send = (on: LiveTask) => retryOnce(() => upload(on, u.stepId, u.type, u.label, u.file, u.name, id, u.supersedes));
  try { return await send(task); }
  catch (e) {
    if (!isStale(e)) throw e;
    const latest = await request<LiveTask>(`/api/v1/tasks/${task.id}`);
    if (latest.currentStepId !== u.stepId || latest.evidence.some(x => x.id === u.supersedes && x.supersededBy)) throw e;
    return send(latest);
  }
}

export async function sendVoice(task: LiveTask, v: NonNullable<QueuedCommand["voice"]>, id: string,
                                saved?: (task: LiveTask) => void): Promise<LiveTask> {
  const withAudio = await attachFile(task, { stepId: v.stepId, type: "audio", label: "Spoken note", file: v.file, name: v.name }, `${id}-upload`);
  saved?.(withAudio);
  const evidenceId = withAudio.evidence.filter(e => e.type === "audio").at(-1)?.id;
  return retryOnce(() => mutate(withAudio, "/turns", { evidenceId, lang: v.lang, character: v.character }, `${id}-turn`));
}

export async function executeQueued(task: LiveTask, command: QueuedCommand, saved?: (task: LiveTask) => void): Promise<LiveTask> {
  if (command.voice) {
    return sendVoice(task, command.voice, command.id, saved);
  }
  if (command.upload) return attachFile(task, command.upload, command.id);
  return retryOnce(() => mutate(task, command.path, command.body, command.id));
}

export async function download(path: string, filename: string): Promise<void> {
  const response = await fetch(`${API_URL}${path}`, { headers: { Authorization: `Bearer ${await token()}` } });
  if (!response.ok) throw new ApiError(response.status, "Download failed");
  const url = URL.createObjectURL(await response.blob());
  const a = document.createElement("a");
  a.href = url; a.download = filename; a.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

export interface TaskVersion { id: string; version: number; state: string; updatedAt: string }

/** Which tasks changed since the screen last loaded them. */
export function changedTasks(known: Array<Pick<LiveTask, "id" | "version">>, latest: TaskVersion[]): string[] {
  const seen = new Map(known.map((t) => [t.id, t.version]));
  const changed = latest.filter((t) => seen.get(t.id) !== t.version).map((t) => t.id);
  const gone = known.filter((t) => !latest.some((x) => x.id === t.id)).map((t) => t.id);
  return [...changed, ...gone];
}
