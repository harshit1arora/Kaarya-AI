"use client";

import { accepts, byNextAction, evidenceKinds, fileIssue, needsCorrection, stepBlocker, type FileKind } from "@/lib/workflow-ui";
import { RoomInput } from "@/components/VoiceRoom";
import { Workspace,SpaceHeader } from "@/components/Workspace";
import { roleTasks } from "@/lib/role-tasks";
import { evidenceType } from "@/lib/evidence-type";
import { WorkerGuide, WorkProfile, ReportSummary } from "@/components/WorkerGuide";
import { useContext, useCallback, useEffect, useRef, useState } from "react";
import { enqueueCommand, queuedCommands, removeQueuedCommand, replaceQueuedCommand, type QueuedCommand } from "@/lib/idb";
import { ApiError, SIGNED_OUT, attachFile, changedTasks, configured, download, executeQueued, isInterrupted, isStale, mutate, request,
  retryOnce, sendVoice, whileWaking, type LivePack, type LiveTask, type TaskVersion } from "@/lib/live-api";
import { workerLang } from "@/lib/voice/workspace";

const displayState = (t: LiveTask) => t.state === "Expert Review" ? "Submitted" : t.state === "Reviewed" ? "Approved" : t.state;
type Identity = { id: string; name: string; role: "worker" | "reviewer" | "admin"; qualification?: string };
type PackSummary = Pick<LivePack, "id" | "version" | "title" | "synthetic">;
type Candidate = { id: string; evidenceId: string; value: string | number; status: string; confidence: number | null };

function message(error: unknown): string {
  if (error instanceof Error && error.name === "TimeoutError") return "The server is taking too long. Refresh to check what was saved before trying again.";
  if (error instanceof Error && error.name === "NotAllowedError") return "Allow microphone access in your browser, or type your note.";
  if (error instanceof Error && error.name === "NotFoundError") return "No microphone found. Type your note instead.";
  if (error instanceof TypeError) return "Connection interrupted. Refresh to check your saved work.";
  return error instanceof Error ? error.message : String(error);
}

const signedOut = (e: unknown) => e instanceof ApiError && e.status === 401;

function Problem({ text }: { text: string }) {
  return <>{text}{text === SIGNED_OUT && <> <a href="/login" target="_blank" rel="noreferrer" style={{ textDecoration: "underline", fontWeight: 650 }}>Sign in</a> in a new tab, then come back here.</>}</>;
}

// Drafts live only for this mounted workspace. A late save can clear only its own key.
function useDraft<T>(key: string, empty: T) {
  const [entries, setEntries] = useState<Map<string, T>>(() => new Map());
  function update(value: T | ((old: T) => T)) {
    setEntries(previous => {
      const next = new Map(previous);
      next.set(key, typeof value === "function"
        ? (value as (old: T) => T)(previous.get(key) ?? empty) : value);
      return next;
    });
  }
  return [entries.get(key) ?? empty, update] as const;
}

export default function LiveWorkspace() {
  const profile = useContext(WorkProfile);
  const [details,showDetails]=useState(false);
  const [working,setWorking]=useState(false);
  const focus = profile?.profession ? roleTasks(profile.profession) : undefined;
  const [validation,setValidation] = useState<{id:string;version:number;ready:boolean}>();
  const [editing,setEditing] = useState("");
  const [identity, setIdentity] = useState<Identity | null>(null);
  const [tasks, setTasks] = useState<LiveTask[]>([]);
  const [task, setTask] = useState<LiveTask | null>(null);
  const [pack, setPack] = useState<LivePack | null>(null);
  const [candidates, setCandidates] = useState<Record<string, Candidate[]>>({});
  const [pending, setPending] = useState(0);
  const [syncItems, setSyncItems] = useState<QueuedCommand[]>([]);
  const [syncConflict, setSyncConflict] = useState(false);
  const [busy, setBusy] = useState(false);
  // Two taps can land before the screen shows it is busy.
  const inFlight = useRef(false);
  const [autoSync, setAutoSync] = useState(true);
  const triedSync = useRef(false);
  const [failedReads, setFailedReads] = useState(0);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const taskKey = JSON.stringify([identity?.id, task?.id]);
  const stepKey = JSON.stringify([taskKey, task?.currentStepId]);
  const [note, setNote] = useDraft(stepKey, "");
  const [transcriptEvidenceId, setTranscriptEvidenceId] = useDraft(stepKey, "");
  const [fieldEntry, setFieldEntry] = useDraft<Record<string, string>>(taskKey, {});
  const [kind, setKind] = useDraft<FileKind | "">(stepKey, "");
  const [syncWarning, setSyncWarning] = useState("");
  const selection = useRef(0);
  const [switching, setSwitching] = useState(false);
  const locked = task?.state === "Reviewed" || task?.state === "Expert Review";
  const editable = identity?.role === "worker" && !locked;
  const taskPending = syncItems.some(item => item.taskId === task?.id);
  const recorder = useRef<MediaRecorder | null>(null);
  const chunks = useRef<Blob[]>([]);
  const [recording, setRecording] = useState(false);
  const [companion, setCompanion] = useState<"Mira" | "Arin">();
  const character = companion ?? (profile?.character === "Arin" ? "Arin" : "Mira");
  const lang = workerLang(profile);

  const selectTask = useCallback(async (id: string) => {
    const ticket = ++selection.current;
    setSwitching(true);
    setError("");
    setNotice("");
    try {
      const next = await request<LiveTask>(`/api/v1/tasks/${id}`);
      const spec = await request<LivePack>(`/api/v1/packs/${encodeURIComponent(next.packId)}/${encodeURIComponent(next.packVersion)}`);
      if (ticket !== selection.current) return;
      setCandidates({});
      setEditing("");
      setTask(next);
      setPack(spec);
    } catch (e) {
      if (ticket === selection.current) setError(message(e));
    } finally {
      if (ticket === selection.current) setSwitching(false);
    }
  }, []);

  useEffect(() => {
    if (task) setTasks(rows => rows.map(row => row.id === task.id ? task : row));
  }, [task]);

  async function refreshQueue(actorId = identity?.id) {
    const items = actorId ? (await queuedCommands()).filter((item) => item.actorId === actorId) : [];
    setSyncItems(items);
    setPending(items.length);
  }

  const refresh = useCallback(async (selectedId?: string) => {
    const [me, packList, taskList] = await Promise.all([
      request<Identity>("/api/v1/me"), request<PackSummary[]>("/api/v1/packs"),
      request<LiveTask[]>("/api/v1/tasks"),
    ]);
    if (me.role==="worker" && focus) {
      const match = (t:LiveTask) => Number(focus.matches.test(t.title+" "+(packList.find(p=>p.id===t.packId&&p.version===t.packVersion)?.title??"")));
      taskList.sort((a,b)=>match(b)-match(a));
    }
    if (me.role !== "worker") { window.location.replace("/admin"); return; }
    taskList.sort(byNextAction);
    setIdentity(me); setTasks(taskList);
    const id = taskList.find(t=>t.id===selectedId)?.id ??
      taskList.find(t=>t.state==="Assigned" || t.state==="In Progress")?.id ?? taskList[0]?.id;
    if (id) await selectTask(id);
    else { setTask(null); setPack(null); }
    await refreshQueue(me.id);
  }, [selectTask,focus]);

  useEffect(() => {
    if (configured()) void whileWaking(() => refresh()).catch((e) => setError(message(e)));
    void refreshQueue().catch(() => undefined);
  }, [refresh]);

  useEffect(() => {
    if (!task || !pack) return;
    let cancelled = false;
    // Keeps trying through a short outage: without these values the worker has nothing to confirm.
    whileWaking(async () => cancelled ? [] : Promise.all(pack.fields.map(async (f) =>
      [f.id, await request<Candidate[]>(`/api/v1/tasks/${task.id}/fields/${f.id}/candidates`)] as const)))
      .then((rows) => { if (!cancelled) setCandidates(Object.fromEntries(rows)); })
      .catch((e) => { if (!cancelled) setError(message(e)); });
    return () => { cancelled = true; };
  }, [task?.id, task?.version, pack?.version]);

  // Keep worker and manager screens in step: poll which tasks changed, then
  // refetch only those. Paused while this screen is mid-action or offline.
  const syncing = useRef(false);
  const syncState = useRef({ tasks, task, busy, switching, recording });
  syncState.current = { tasks, task, busy, switching, recording };
  useEffect(() => {
    if (!identity || !configured()) return;
    async function sync() {
      const s = syncState.current;
      if (syncing.current || s.busy || s.switching || s.recording || !navigator.onLine ||
          document.visibilityState !== "visible") return;
      syncing.current = true;
      try {
        const latest = await request<TaskVersion[]>("/api/v1/tasks/versions");
        setSyncWarning("");
        // Compare against the open detail, even if a previous list request succeeded
        // but the subsequent detail request failed.
        const changed = changedTasks(s.tasks.map(row => row.id === s.task?.id ? s.task : row), latest);
        if (!changed.length) return;
        const fresh = syncState.current;
        if (fresh.busy || fresh.switching || fresh.recording) return;
        const ticket = selection.current;
        const updated = await request<LiveTask[]>("/api/v1/tasks");
        if (selection.current !== ticket || syncState.current.busy || syncState.current.switching || syncState.current.recording) return;
        setTasks(rows => updated.map(t => {
          const existing = rows.find(row => row.id === t.id);
          return existing && existing.version > t.version ? existing : t;
        }).sort(byNextAction));
        if (!fresh.task && updated.length) {
          await selectTask([...updated].sort(byNextAction)[0].id);
          return;
        }
        if (fresh.task && changed.includes(fresh.task.id)) {
          const next = await request<LiveTask>(`/api/v1/tasks/${fresh.task.id}`);
          setTask(current => current?.id === next.id && current.version < next.version ? next : current);
        }
      } catch (e) { setSyncWarning(signedOut(e) ? SIGNED_OUT : "Could not check for updates. Retrying automatically."); }
      finally { syncing.current = false; }
    }
    const timer = setInterval(() => void sync(), 15000);
    const wake = () => { triedSync.current = false; setAutoSync(true); void sync(); };
    window.addEventListener("focus", wake);
    window.addEventListener("online", wake);
    document.addEventListener("visibilitychange", wake);
    return () => { clearInterval(timer); window.removeEventListener("focus", wake); window.removeEventListener("online", wake);
                   document.removeEventListener("visibilitychange", wake); };
  }, [identity, selectTask]);

  useEffect(() => {
    if (!identity || busy || switching || recording) return;
    const onOnline = () => void replay();
    window.addEventListener("online", onOnline);
    // The phone can stay "online" while the server is out of reach, so saved work must not wait for that event alone.
    const timer = pending && autoSync && !syncConflict ? setTimeout(onOnline, triedSync.current ? 10000 : 1000) : undefined;
    return () => { window.removeEventListener("online", onOnline); clearTimeout(timer); };
    // replay reads current state when the connection returns
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [identity, task?.id, busy, switching, recording, pending, autoSync, syncConflict]);

  useEffect(() => {
    const processing = task?.evidence.find((e) => e.status === "processing" && !e.supersededBy);
    if (!processing || !task || !editable || busy || switching || !navigator.onLine) return;
    let cancelled = false;
    const timer = setTimeout(() => {
      void mutate(task, `/evidence/${processing.id}/process`).then((next) => {
        if (cancelled) return;
        setFailedReads(0);
        setTask(current => current?.id === next.id && current.version <= next.version ? next : current);
      }).catch(() => { if (!cancelled) setFailedReads(n => n + 1); }); // tries again, more slowly
    }, 4000 * Math.min(2 ** failedReads, 8));
    return () => {cancelled=true; clearTimeout(timer);};
  }, [task, editable, busy, switching, failedReads]);

  async function replay() {
    if (!identity || !navigator.onLine || inFlight.current) return;
    inFlight.current = true;
    triedSync.current = true;
    let problem = "";
    setBusy(true); setError("");
    try {
      const commands = (await queuedCommands()).filter((item) => item.actorId === identity.id);
      const snapshots = new Map<string, LiveTask>();
      for (const command of commands) {
        let current = snapshots.get(command.taskId);
        if (!current) {
          // Send it as of the version it was made on: the server recognises work that already
          // arrived, and refuses it if someone else changed the task meanwhile.
          current = { ...await request<LiveTask>(`/api/v1/tasks/${command.taskId}`), version: command.baseVersion };
        }
        let stored: LiveTask | undefined;
        const updated = await executeQueued(current, command, t => { stored = t; }).catch(e => {
          // The recording arrived but could not be read. Sending it again would not help, so let the queue go on.
          if (!stored || isInterrupted(e) || signedOut(e)) throw e;
          problem = message(e);
          return stored;
        });
        snapshots.set(command.taskId, updated);
        await removeQueuedCommand(command.id);
        // The rest of the queue builds on this change, even if the connection drops again now.
        for (const later of commands.slice(commands.indexOf(command) + 1))
          if (later.taskId === command.taskId) await replaceQueuedCommand({ ...later, baseVersion: updated.version });
      }
      await refreshQueue();
      setSyncConflict(false);
      await refresh(task?.id);
      setNotice(commands.length ? "Your saved work has been sent." : "");
      if (problem) setError(problem);
    } catch (e) {
      await refreshQueue();
      if (isStale(e)) {
        setSyncConflict(true);
        setError("This task changed before your saved work was sent. Open Check evidence and choose Retry after review.");
      } else if (!isInterrupted(e)) { setAutoSync(false); setError(message(e)); }
    }
    finally { inFlight.current = false; setBusy(false); }
  }

  async function queue(command: Omit<QueuedCommand, "id" | "actorId" | "createdAt">, id = crypto.randomUUID()) {
    if (!identity) throw new Error("Sign in before saving an offline action");
    await enqueueCommand({ ...command, id, actorId: identity.id, createdAt: new Date().toISOString() });
    await refreshQueue();
    setAutoSync(true);
    setNotice("Saved on this device. It will be sent when the connection is back.");
  }

  async function act(path: string, body?: Record<string, unknown>): Promise<boolean> {
    if (!task || busy || switching || recording || inFlight.current) return false;
    inFlight.current = true;
    setError(""); setNotice("");
    const id = crypto.randomUUID();
    const command = { taskId: task.id, baseVersion: task.version, path, body };
    const finalAction = path === "/review" || path === "/submit";
    setBusy(true);
    try {
      if (finalAction && !navigator.onLine) throw new Error("Reconnect before submitting a decision or report.");
      if (!navigator.onLine) await queue(command, id);
      else {
        try {
          const updated = await retryOnce(() => mutate(task, path, body, id));
          setTask(current => current?.id === updated.id ? updated : current);
        } catch (e) {
          if (!finalAction && (signedOut(e) || (e instanceof TypeError && !navigator.onLine))) {
            await queue(command, id);
            if (signedOut(e)) holdUntilSignedIn();
          } else if (e instanceof TypeError || (e instanceof Error && e.name === "TimeoutError") ||
                     (e instanceof ApiError && (e.status === 409 || e.status >= 500))) {
            // A lost response may follow a successful write. Never blindly replay it.
            const latest = await request<LiveTask>("/api/v1/tasks/" + task.id);
            if (latest.version > task.version) {
              setTask(current => current?.id === latest.id && current.version < latest.version ? latest : current);
              setNotice("The record changed. Check your saved evidence before trying again.");
              return false;
            }
            throw e;
          } else throw e;
        }
      }
      return true;
    } catch (e) {
      setError(message(e));
      return false;
    } finally { inFlight.current = false; setBusy(false); }
  }

  function holdUntilSignedIn() {
    setAutoSync(false);
    setNotice("Saved on this device. It will be sent after you sign in.");
    setError(SIGNED_OUT);
  }

  // Photos and recordings cannot be typed again, so keep them whenever they could not be sent.
  async function keep(e: unknown, command: Parameters<typeof queue>[0], id: string) {
    if (!isInterrupted(e) && !signedOut(e)) { setError(message(e)); return; }
    await queue(command, id);
    if (signedOut(e)) holdUntilSignedIn();
  }

  async function capture(file: File, type: FileKind, supersedes?: string) {
    if (!task || busy || switching || recording || inFlight.current) return;
    const problem = fileIssue(type, file);
    if (problem) { setError(problem); return; }
    const stepId = task.currentStepId;
    const id = crypto.randomUUID();
    const command = { taskId: task.id, baseVersion: task.version, path: "/evidence",
                      upload: { stepId, type, label: file.name, file, name: file.name, supersedes } };
    if (!navigator.onLine) {
      await queue(command, id);
      return;
    }
    inFlight.current = true;
    setBusy(true); setError(""); setNotice("");
    try { setTask(await attachFile(task, command.upload, id)); }
    catch (e) { await keep(e, command, id); }
    finally { inFlight.current = false; setBusy(false); }
  }

  async function voice(blob: Blob, name: string) {
    if (!task) return;
    const id = crypto.randomUUID();
    const command = { taskId: task.id, baseVersion: task.version, path: "/turns",
                      voice: { stepId: task.currentStepId, file: blob, name, lang, character } };
    if (!navigator.onLine || inFlight.current) {
      await queue(command, id);
      return;
    }
    inFlight.current = true;
    setBusy(true); setError(""); setNotice("");
    try { setTask(await sendVoice(task, command.voice, id, setTask)); }
    catch (e) { await keep(e, command, id); }
    finally { inFlight.current = false; setBusy(false); }
  }

  async function toggleRecording() {
    if (recorder.current?.state === "recording") { recorder.current.stop(); setRecording(false); return; }
    if (inFlight.current) return;
    inFlight.current = true;
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      // Firefox records Ogg by default, which the server does not accept.
      const mimeType = ["audio/webm", "audio/mp4"].find(x => MediaRecorder.isTypeSupported(x));
      const instance = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
      chunks.current = [];
      instance.ondataavailable = (event) => { if (event.data.size) chunks.current.push(event.data); };
      instance.onstop = () => {
        stream.getTracks().forEach((track) => track.stop());
        const mime = instance.mimeType || "audio/webm";
        void voice(new Blob(chunks.current, { type: mime }), mime.includes("mp4") ? "note.m4a" : "note.webm");
      };
      instance.start(); recorder.current = instance; setRecording(true);
    } catch (e) { setError(message(e)); }
    finally { inFlight.current = false; }
  }

  async function enterField(fieldId: string, evidenceId: string, type: string, unit?: string) {
    const raw = fieldEntry[fieldId]?.trim();
    if (!raw || (type === "boolean" && !["true","false"].includes(raw))) {
      setError("Enter a known value before adding this observation.");
      return;
    }
    const value = type === "number" ? Number(raw) : type === "boolean" ? raw === "true" : raw;
    if (type === "number" && !Number.isFinite(value)) { setError("Enter a valid number."); return; }
    if (await act("/fields", { fieldId, evidenceId, value, unit })) setFieldEntry((current) => ({ ...current, [fieldId]: "" }));
  }

  const currentStep = pack?.steps.find((step) => step.id === task?.currentStepId);
  const correctionStep = pack?.steps.find(s => s.id === task?.correction?.stepId);
  const incomplete = pack?.steps.filter(s => s.mandatory && task?.stepStatus[s.id] !== "completed") ?? [];
  const failures = task?.validation.filter((rule) => rule.result === "fail") ?? [];

  const hasDraft = !!note.trim() || Object.values(fieldEntry).some(x => !!x.trim());
  useEffect(() => {
    if (!task || !editable || task.readyForReview !== undefined) return;
    let cancelled = false;
    whileWaking(() => request<{taskVersion:number;readyForReview:boolean}>(`/api/v1/tasks/${task.id}/validation`))
      .then(result => {
        if (!cancelled) setValidation({id:task.id,version:result.taskVersion,ready:result.readyForReview});
      }).catch(e=>{if(!cancelled)setError(message(e))});
    return () => {cancelled=true};
  }, [task,editable]);
  const ready = task && (task.readyForReview ?? (validation?.id === task.id && validation.version === task.version && validation.ready));
  const showReport = locked || (ready && editing !== taskKey && !hasDraft);
  const needsFix = editable && (task?.correction || (task?.state==="In Progress" && task.reviewer.remarks));
  const onHome=identity?.role==="worker" && !working;
  const feedback=task?.correction?.resolved ? "" : needsFix && task?.reviewer.remarks;
  async function refreshList() {
    if (busy || switching || recording) return;
    setBusy(true);
    setError("");
    try {
      await refresh(task?.id);
      setSyncWarning("");
    } catch (e) { setError(message(e)); }
    finally { setBusy(false); }
  }
  const required = evidenceKinds(currentStep);
  const fileKind = kind;
  // Let the checklist choose the next missing source unless the worker overrides it.
  const accept = fileKind ? accepts[fileKind] : "image/png,image/jpeg,image/webp,application/pdf";
  const kindPicker = required.length > 0 && (
    <select className="select select-sm" aria-label="Evidence type" value={fileKind}
      disabled={busy || switching || recording} onChange={e=>setKind(e.target.value as FileKind)}>
      <option value="">Automatic · Follow checklist</option>
      {(["photo","document","form"] as const).map(k =>
        <option key={k} value={k}>{k === "photo" ? "Photo" : k === "form" ? "Form" : "Document"}{required.includes(k) ? " · Required" : ""}</option>)}
    </select>
  );
  function attach(file: File) {
    const category = fileKind || evidenceType(file.type, currentStep, task?.evidence ?? []);
    void capture(file, category);
  }
  const blocker = task && stepBlocker(task, taskPending, hasDraft);
  const statusText = switching ? "Opening assignment…" : busy ? "Updating your task…" :
    recording ? "Stop recording to continue." : blocker;
  const slowRead = failedReads > 1 && blocker && !taskPending && "Reading is taking longer than usual. Still trying. You can also replace the file in Check evidence.";
  const outstanding = tasks.filter(t => t.id !== task?.id).sort(byNextAction);
  const assignmentNotice = [outstanding.find(needsCorrection), outstanding.find(t => t.state === "Assigned")].map(nextTask => nextTask && (
    <div key={nextTask.id} role="status" className="assignment-update">
      <span>{needsCorrection(nextTask) ? "Correction requested" : "New assignment"} · {nextTask.title}</span>
      <button type="button" disabled={busy || switching || recording}
        onClick={() => void selectTask(nextTask.id)}>Open assignment</button>
    </div>
  ));
  const canSubmit = ready && !taskPending && !failures.length && !hasDraft && !recording;
  const immersive=working && editable && !details && !showReport && !!task && !!pack && identity?.role==="worker";
  async function recordNote(){
                  if (note.trim() && await act("/turns", { text: note.trim(), evidenceId: transcriptEvidenceId || undefined, lang, character })) {
                    setNote(""); setTranscriptEvidenceId("");
                  }
  }
  const audioSelect=task && task.evidence.some((e) => e.type === "audio" && !e.transcript) && <select className="select w-full" value={transcriptEvidenceId}
                  onChange={(event) => setTranscriptEvidenceId(event.target.value)}>
                  <option value="">Typed note without an audio clip</option>
                  {task.evidence.filter((e) => e.type === "audio" && !e.transcript).map((e) => <option key={e.id} value={e.id}>Attach typed transcript to {e.label} · {e.id.slice(-6)}</option>)}
                </select>;
  const room=immersive && task ? {
    back:()=>setWorking(false),details:()=>showDetails(true),
    notice:<>{statusText && !(taskPending && !busy && (error || notice)) && <p role="status">{statusText}</p>}{slowRead&&<p role="status">{slowRead}</p>}{error&&<p role="alert"><Problem text={error}/></p>}{notice&&<p role="status">{notice}</p>}{feedback&&<p>{feedback}</p>}</>,
    composer:<>
      <div className="room-options">
        {audioSelect}{kindPicker}
        <button disabled={busy||recording||switching} onClick={()=>showDetails(true)}>Check evidence</button>
        <button disabled={!!statusText}
          onClick={()=>void act(`/steps/${task.currentStepId}/complete`)}>Complete step</button>
      </div>
      <RoomInput value={note} onText={setNote} send={()=>void recordNote()} disabled={busy||switching||recording}
        listening={recording} toggle={()=>void toggleRecording()} micDisabled={busy||switching}
        placeholder="Speak or type an observation" micLabel={recording?"Stop recording":"Record voice"} sendLabel="Record note"
        file={{label:fileKind ? "Attach "+fileKind : "Photo or document",accept,upload:attach}}/>
    </>
  }:undefined;
  return (
    <>
      <link rel="stylesheet" href="/daisyui.css" />
      <link rel="stylesheet" href="/assignment.css" />
      {onHome && identity ? <Workspace name={profile?.displayName || identity.name} profession={profile?.profession || "Other field work"} companion={character} change={setCompanion}
       label={task ? (pack?.synthetic?"Practice task":"Assigned task")+" / "+task.code:"Assignments"}
       title={switching?"Opening your assignment":task?.title || (error?"Unable to load your task":"No assignments yet")}
       status={switching || !task ? undefined : task.state==="Reviewed" ? "Approved" : locked ? "Submitted" : feedback ? "Changes requested" : showReport ? "Ready to submit" : undefined}
       description={switching?"Checking your progress...":!task?"New tasks from your manager will appear here.":locked?(task.state==="Reviewed"?(task.reviewer.remarks || "Review complete"):(task.managerName ? "Submitted to your manager" : "Submitted for review")):feedback || (showReport?"Check your observations and evidence before submitting.":currentStep?.instruction || currentStep?.title || "Open your task to see what comes next.")}
       action={!task?"Check for assignments":locked?"View report":showReport?"Review report":feedback?"Fix observation":(task.state==="Assigned"?"Start":"Continue")+" with "+character}
       open={task?()=>{showDetails(false);setWorking(true)}:refreshList} disabled={busy||switching}
       steps={pack?.steps||[]} progress={task?.stepStatus} current={showReport?undefined:task?.currentStepId}
       notice={<>{assignmentNotice}{syncWarning && <p role="status"><Problem text={syncWarning}/></p>}{error&&error!==syncWarning&&<p role="alert"><Problem text={error}/></p>}{pending>0&&<p role="status">{pending} changes waiting to sync. Open your task to check them.</p>}</>}>
       {tasks.length>1 && <label>Assignment <select value={task?.id||""} disabled={busy||switching} onChange={e=>void selectTask(e.target.value)}>{!task&&<option value="" disabled>Choose a task</option>}{tasks.map(t=><option key={t.id} value={t.id}>{t.code} / {t.title} / {displayState(t)}</option>)}</select></label>}
       {task && <small>{task.managerName && "Manager · "+task.managerName+" · "}{task.priority === "high" ? "High priority · " : ""}{task.site}{task.dueAt ? " · Due "+new Date(task.dueAt).toLocaleString() : ""}</small>}
       {task && <button onClick={refreshList} disabled={busy||switching}>Refresh assignments</button>}
      </Workspace> : <>
      {!room&&<SpaceHeader/>}
      <div className="mx-auto max-w-6xl space-y-5 px-4 py-6 sm:px-6">
        {!room&&<>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div><h1 className="text-2xl font-semibold">{identity?.role==="worker"?"My assignments":"Assignment workspace"}</h1>
            <p className="text-sm opacity-70">{identity?.role==="worker"?profile?.profession:"Tasks"}</p></div>
          {identity?.role==="worker" && <button className="btn btn-sm" disabled={recording||busy||switching} onClick={()=>setWorking(false)}>Back to dashboard</button>}
          {details && editable && !showReport && <button className="btn btn-primary" disabled={busy||recording||switching} onClick={()=>showDetails(false)}>Return to Copilot</button>}
        </div>

        {!configured() && <div role="alert" className="alert alert-warning">The backend URL is not configured for this deployment yet.</div>}
        {error && <div role="alert" className="alert alert-error break-words"><span><Problem text={error}/></span></div>}
        {notice && <div role="status" className="alert alert-info">{notice}</div>}

        {configured() && !identity && (error
            ? <button className="btn" onClick={refreshList}>Retry loading assignments</button>
            : <p role="status" className="text-sm opacity-70">Loading your assignments... The first connection can take a minute.</p>)}

        </>}
          {identity?.role==="worker" && <WorkerGuide room={room} profile={profile} task={task} pack={pack} recording={recording} busy={busy || switching} report={!!showReport}
                                       character={character} onCharacter={setCompanion} />}
        {identity && !room && <>
          {syncWarning && syncWarning !== error && <p role="status"><Problem text={syncWarning}/></p>}
          {slowRead && <p role="status">{slowRead}</p>}
          {busy && <p role="status">Updating your task…</p>}
          <div className="flex flex-wrap items-center gap-2">
            {identity.role!=="worker" && <span className="badge badge-outline">{identity.name} · {identity.role}</span>}
            {(identity.role!=="worker" || pending>0 || !navigator.onLine) && <><span className={`badge ${typeof navigator !== "undefined" && navigator.onLine ? "badge-success" : "badge-warning"}`}>{typeof navigator !== "undefined" && navigator.onLine ? "Online" : "Offline"}</span>
            <span className={`badge ${pending ? "badge-warning" : "badge-success"}`}>{pending} pending sync</span>
            <button className="btn btn-sm" onClick={() => void replay()} disabled={busy || switching || recording || !navigator.onLine || !pending}>Sync now</button></>}
            <button className="btn btn-sm" onClick={refreshList} disabled={busy || switching || recording}>Refresh</button>
          </div>
          {syncItems.length > 0 && <div className="card card-border bg-base-100"><div className="card-body">
            <h2 className="card-title">Pending sync</h2>
            <p className="text-sm">Queued actions are stored on this device. They do not change the review dossier until the server accepts them.</p>
            {syncItems.map((item) => <div key={item.id} className="flex flex-wrap items-center justify-between gap-2 text-sm">
              <span>{item.upload ? `Upload ${item.upload.label}` : item.voice ? "Voice turn" : item.path} · task {item.taskId.slice(-8)}</span>
              <button className="btn btn-xs" onClick={async () => { await removeQueuedCommand(item.id); await refreshQueue(); }}>Discard</button>
            </div>)}
            {syncConflict && task && <div role="alert" className="alert alert-warning">
              Review the latest task above, then explicitly retry its queued actions against this version.
              <button className="btn btn-sm" onClick={async () => {
                const latest = await request<LiveTask>(`/api/v1/tasks/${task.id}`);
                setTask(latest);
                for (const item of await queuedCommands()) {
                  if (item.actorId === identity.id && item.taskId === task.id)
                    await replaceQueuedCommand({ ...item, baseVersion: latest.version });
                }
                setSyncConflict(false); await replay();
              }}>Retry after review</button>
            </div>}
          </div></div>}


          <div className="grid gap-4 lg:grid-cols-[220px_minmax(0,1fr)] assignment-grid">
            <div className="card card-border h-fit bg-base-100"><div className="card-body">
              <h2 className="card-title">Tasks</h2>
              {identity.role==="worker" && focus && <p className="text-sm">{focus.tip}</p>}
              {tasks.length === 0 && <p className="text-sm">No tasks assigned yet.</p>}
              {tasks.map((item) => <button key={item.id} disabled={busy || recording} aria-pressed={task?.id===item.id} className={`btn justify-start text-left ${task?.id === item.id ? "btn-primary" : ""}`}
                onClick={() => void selectTask(item.id).catch((e) => setError(message(e)))}>{identity.role==="worker" && focus ? <span className="whitespace-normal">{item.title}<br/>{item.code} · {displayState(item)}</span> : <>{item.code} · {displayState(item)}</>}</button>)}
            </div></div>

            {switching && <p role="status">Opening task…</p>}
            {task && pack && !switching && <fieldset key={task.id} disabled={busy} className="min-w-0 space-y-4 assignment-body rb-live">
              <div className="card card-border bg-base-100"><div className="card-body">
                <div className="flex flex-wrap items-center justify-between gap-2"><h2 className="card-title">{task.title}</h2><span className="badge">{displayState(task)} · v{task.version}</span></div>
                <p className="text-sm">{pack.title} · v{pack.version}</p>
                {needsFix && !task.correction && <div role="status" className="alert alert-warning">Changes requested · {task.reviewer.remarks}</div>}
                {task.correction && <div role="status" className="rounded-lg border border-amber-500 p-3">
                  <strong>{task.correction.resolved ? "Correction ready for review" : "Changes requested"} · {correctionStep?.title}</strong>
                  <p>{task.reviewer.remarks}</p>
                  {!task.correction.resolved && editable && <p>{task.correction.changed
                    ? "Check your update and complete this step."
                    : "Update the observation or replace the evidence below."}</p>}
                </div>}
                {locked && <div role="status" className="rounded-lg border p-3">
                  <strong>{task.state === "Reviewed" ? "Review complete" : (task.managerName ? "Submitted to your manager" : "Submitted for review")}</strong>
                  {task.state === "Reviewed" && <>
                    <p>{task.reviewer.name} {task.reviewer.signedAt && new Date(task.reviewer.signedAt).toLocaleString()}</p>
                    <p>{task.reviewer.conclusion}</p><p>{task.reviewer.remarks}</p>
                  </>}
                </div>}
                {task.synthetic && <div role="alert" className="alert alert-warning">Synthetic task data. This is not an official organizer checklist.</div>}
                <details><summary>Checklist progress</summary><div className="flex flex-wrap gap-2">{[...pack.steps].sort((a, b) => a.order - b.order).map((step) =>
                  <span className={`badge ${step.id === task.currentStepId ? "badge-primary" : "badge-outline"}`} key={step.id}>{step.title}: {task.stepStatus[step.id]}</span>)}</div></details>
              </div></div>

              {(showReport || identity.role!=="worker") && <ReportSummary task={task} pack={pack} />}
              {editable && showReport && <button className="btn btn-sm" onClick={()=>setEditing(taskKey)}>Edit observations</button>}
              {editable && !showReport && <div className="card card-border bg-base-100"><div className="card-body space-y-3">
                <h2 className="card-title">{currentStep?.title || task.currentStepId}</h2>
                {currentStep?.evidenceRequired?.filter(r=>r.min>0).map(r=><p key={r.type+r.label}>Required · {r.label} ({r.min} {r.type})</p>)}
                {failures.filter(r=>r.stepId===task.currentStepId).map(r=><p className="assignment-issue" key={r.ruleId}>{r.reason}</p>)}
                {task.messages.length>0 && <div role="log" className="space-y-2">
                  {task.messages.filter(m=>!m.stepId || m.stepId===task.currentStepId).slice(-6).map(m=><p key={m.id}>
                    <strong>{m.role==="worker"?"You":"Copilot"}</strong> · {m.text}
                  </p>)}
                </div>}
                <form className="flex flex-col gap-2 sm:flex-row" onSubmit={async (event) => {
                  event.preventDefault();
                  await recordNote();
                }}>
                  <input className="input w-full" placeholder="Speak or type an observation" value={note} onChange={(e) => setNote(e.target.value)} />
                  <button className="btn" disabled={busy || !note.trim()}>Record note</button>
                </form>
                {audioSelect}
                <div className="flex flex-wrap gap-2"><button className={`btn ${recording ? "btn-error" : ""}`} onClick={() => void toggleRecording()} disabled={busy}>
                  {recording ? "Stop recording" : "Record voice"}</button>
                  {kindPicker}<label className="text-sm">{fileKind ? "Attach "+fileKind : "Photo or document"}<input className="file-input mt-1 w-full" type="file" accept={accept} disabled={recording}
                    onChange={(event) => { const file = event.target.files?.[0]; if (file) attach(file); event.target.value = ""; }} /></label></div>

              </div></div>}

              <div className="card card-border bg-base-100"><div className="card-body">
                <h2 className="card-title">Attached evidence</h2>{!task.evidence.length&&<p>No sources attached yet.</p>}
                <div className="rb-files">{task.evidence.map((item) => <div key={item.id} id={"proof-"+item.id} className="rounded-lg border p-2 text-sm">
                  <div className="flex flex-wrap gap-2"><strong>{item.label}</strong><span className="badge badge-outline">{item.type}</span>
                    <span className="badge badge-outline">{item.quality}</span><span className="badge badge-outline">{item.status}</span></div>
                  <small>{pack.steps.find(step=>step.id===item.stepId)?.title||item.stepId} · {item.id.slice(-6)}</small>
                  {item.supersededBy&&<p>Replaced by a newer source</p>}
                  {item.transcript && <p>{item.transcript}</p>}
                  {item.dataUrl && item.mime?.startsWith("image/") && <img src={item.dataUrl} alt={item.label} className="mt-2 max-h-48 rounded object-contain" />}
                  {item.dataUrl && item.type === "audio" && <audio className="mt-2 w-full" controls src={item.dataUrl} />}
                  {["photo","audio","document","form"].includes(item.type) && <button className="btn btn-xs mt-2" onClick={() => void download(`/api/v1/tasks/${task.id}/evidence/${item.id}/file`, item.label).catch((e) => setError(message(e)))}>
                    {["document","form"].includes(item.type) ? "Open document" : "Download original " + item.type}
                  </button>}
                  {editable && !showReport && !item.supersededBy && Object.hasOwn(accepts, item.type) && item.stepId === task.currentStepId &&
                    <label className="mt-2 block text-xs">{item.type === "photo" ? "Retake photo" : "Replace "+item.type}<input className="file-input file-input-sm mt-1 w-full" type="file" disabled={recording} accept={accepts[item.type as FileKind]}
                      onChange={(event) => { const file = event.target.files?.[0]; if (file) void capture(file, item.type as FileKind, item.id); event.target.value = ""; }} /></label>}
                </div>)}</div>
                {!showReport&&<div className="space-y-3">{pack.fields.filter(field=>!editable || showReport || editing===taskKey || needsFix || field.stepId===task.currentStepId || task.conflicts.some(c=>!c.resolved && c.fieldId===field.id) || (task.stepStatus[field.stepId]==="completed" && failures.some(r=>r.stepId===field.stepId))).map((field) => {
                  const state = task.fields[field.id];
                  const usable = task.evidence.filter((e) => !e.supersededBy && e.stepId === field.stepId && e.status === "ready" && !["blurred", "dark", "glare", "unreadable"].includes(e.quality));
                  const fieldCandidates = candidates[field.id] || [];
                  const conflict = task.conflicts.find((c) => c.fieldId === field.id && !c.resolved);
                  return <div key={field.id} className="rounded-lg border p-3">
                    <div className="flex flex-wrap items-center gap-2"><strong>{field.label}</strong><span className="badge badge-outline">{state?.state || "missing"}</span>
                      <span>{typeof state?.value === "boolean" ? (state.value ? "Yes" : "No") : state?.value ?? "—"} {state?.unit}</span></div>
                    {editable && !showReport && field.sourceKind !== "calculated" && <div className="mt-2 flex flex-wrap gap-2">
                      {field.type==="boolean" ?
                      <select aria-label={field.label} className="select select-sm" value={fieldEntry[field.id] || ""}
                        onChange={e=>setFieldEntry({...fieldEntry,[field.id]:e.target.value})}>
                        <option value="">Unknown · choose an answer</option>
                        <option value="true">Yes</option><option value="false">No</option>
                      </select> :
                      field.enumOptions?.length ?
                      <select aria-label={field.label} className="select select-sm" value={fieldEntry[field.id] || ""}
                        onChange={e=>setFieldEntry({...fieldEntry,[field.id]:e.target.value})}>
                        <option value="">Choose an answer</option>
                        {field.enumOptions.map(option=><option key={option}>{option}</option>)}
                      </select> :
                      <input aria-label={field.label} className="input input-sm" placeholder="Value from evidence" value={fieldEntry[field.id] || ""}
                        onChange={(e) => setFieldEntry({ ...fieldEntry, [field.id]: e.target.value })} />}
                      <select aria-label={"Proof for "+field.label} className="select select-sm" id={`proof-${field.id}`} defaultValue=""><option value="">Choose proof</option>
                        {usable.map((e) => <option key={e.id} value={e.id}>{e.label} · {e.id.slice(-6)}</option>)}</select>
                      <button className="btn btn-sm" disabled={busy || !usable.length || !fieldEntry[field.id]?.trim()} onClick={() => {
                        const selected = (document.getElementById(`proof-${field.id}`) as HTMLSelectElement).value;
                        if (selected) void enterField(field.id, selected, field.type, field.unit);
                        else setError("Choose the supporting evidence first.");
                      }}>Add from proof</button>
                    </div>}
                    {!showReport && fieldCandidates.map((candidate) => <div key={candidate.id} className="mt-2 flex flex-wrap items-center gap-2 text-sm">
                      <span>{String(candidate.value)} {field.unit} · {candidate.evidenceId.slice(-6)} · {candidate.status}</span>
                      {editable && !showReport && !conflict && candidate.status === "proposed" &&
                        <button className="btn btn-xs" disabled={busy} onClick={() => void act(`/fields/${field.id}/confirm`, { candidateId: candidate.id })}>Confirm</button>}
                    </div>)}
                    {editable && !showReport && conflict && <div role="group" aria-label={"Conflicting values for "+field.label} className="assignment-issue mt-3 space-y-2">
                      <p className="text-sm">These sources disagree. Choose the correct value.</p>
                      <div className="flex flex-wrap gap-2">{conflict.values.map((v) =>
                        <button className="btn btn-sm" key={v.candidateId} disabled={busy}
                          onClick={() => void act(`/conflicts/${conflict.id}/resolve`, { candidateId: v.candidateId })}>
                          Accept {String(v.value)} from {v.evidenceId.slice(-6)}</button>)}</div>
                    </div>}
                  </div>;
                })}</div>}
              </div></div>

              <div className="card card-border bg-base-100"><div className="card-body">
                <h2 className="card-title">{showReport?"Review and handoff":"Next action"}</h2>
                {editable && !showReport && statusText && <p role="status">{statusText}</p>}
                {editable && !showReport && !ready && <div className="card-actions justify-end"><button className="btn btn-primary" disabled={!!statusText}
                  onClick={() => void act(`/steps/${task.currentStepId}/complete`)}>Complete step</button></div>}
                {editable && ready && !showReport && <button className="btn btn-primary" disabled={hasDraft} onClick={()=>setEditing("")}>Review report</button>}
                {failures.length ? failures.filter(r=>!editable || !r.stepId || task.stepStatus[r.stepId]==="completed").map((rule) => <p key={rule.ruleId} className="text-sm">⚠ {rule.reason}</p>) : <p className="text-sm">No blocking rule failures.</p>}
                {task.escalations.map((e) => <p key={e.id} className="text-sm">Escalated: {e.workerRequest} · {e.status}</p>)}
                <div className="card-actions justify-end">
                  {editable && <>
                    {incomplete.length>0 && <p>{incomplete.length} required step{incomplete.length===1?"":"s"} remaining.</p>}
                    {hasDraft && <p>Save or clear unsaved entries first.</p>}
                    {taskPending && <p>Sync pending changes before submission.</p>}
                    {showReport && <button className="btn btn-primary" disabled={busy || !canSubmit}
                      onClick={() => void act("/submit")}>{needsFix ? "Resubmit for review" : "Submit for review"}</button>}
                  </>}
                  {(task.state === "Expert Review" || task.state === "Reviewed") && <>
                    <button className="btn" onClick={() => void download(`/api/v1/tasks/${task.id}/dossier.json`, `${task.code}.json`).catch((e) => setError(message(e)))}>JSON</button>
                    <button className="btn" onClick={() => void download(`/api/v1/tasks/${task.id}/dossier.pdf`, `${task.code}.pdf`).catch((e) => setError(message(e)))}>PDF</button>
                  </>}
                </div>
              </div></div>

            </fieldset>}
          </div>
        </>}
      </div>
      </>}
    </>
  );
}
