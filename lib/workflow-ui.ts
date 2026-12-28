import type { LivePack, LiveTask } from "./live-api";

export type FileKind = "photo" | "document" | "form";
export const accepts: Record<FileKind, string> = {
  photo: "image/jpeg,image/png,image/webp",
  document: "image/jpeg,image/png,image/webp,application/pdf",
  form: "image/jpeg,image/png,image/webp,application/pdf",
};

export function evidenceKinds(step?: LivePack["steps"][number]): FileKind[] {
  const kinds = step?.evidenceRequired?.flatMap(({ type, min }) =>
    min > 0 && Object.hasOwn(accepts, type) ? [type as FileKind] : [],
  );
  return [...new Set(kinds)];
}

export function fileIssue(kind: FileKind, file: Pick<File, "size" | "type">) {
  if (!file.size || file.size > 16 * 1024 * 1024)
    return "Choose a non-empty file up to 16 MB.";
  if (!accepts[kind].split(",").includes(file.type))
    return kind === "photo"
      ? "Choose a JPG, PNG or WebP photo."
      : "Choose a JPG, PNG, WebP or PDF for this " + kind + ".";
}

type Row = Pick<
  LiveTask,
  "state" | "priority" | "dueAt" | "correction" | "reviewer"
>;
export function needsCorrection(t: Row) {
  return (
    t.state === "In Progress" &&
    (t.correction ? !t.correction.resolved : !!t.reviewer.remarks)
  );
}
function rank(t: Row) {
  if (needsCorrection(t)) return 0;
  if (t.state === "Assigned" || t.state === "In Progress") return 1;
  return t.state === "Expert Review" ? 2 : 3;
}
const urgency = (t: Row) =>
  t.priority === "high" ? 0 : t.priority === "low" ? 2 : 1;
const deadline = (t: Row) =>
  t.dueAt ? Date.parse(t.dueAt) : Number.MAX_SAFE_INTEGER;
export function byNextAction(a: Row, b: Row) {
  return (
    rank(a) - rank(b) ||
    (rank(a) < 2 ? urgency(a) - urgency(b) || deadline(a) - deadline(b) : 0)
  );
}

export function stepBlocker(task: LiveTask, pending: boolean, draft: boolean) {
  if (pending) return "Sync your saved changes before completing this step.";
  if (draft) return "Save or clear your typed note or field value first.";
  if (
    task.evidence.some(
      (e) =>
        e.stepId === task.currentStepId &&
        !e.supersededBy &&
        e.status === "processing",
    )
  )
    return "Checking the uploaded evidence…";
  return task.validation.find(
    (r) => r.result === "fail" && r.stepId === task.currentStepId,
  )?.reason;
}
