"use client";
import Link from "next/link";
import { Workspace } from "./Workspace";
import { GuestPractice } from "./WorkProfile";
import { useContext, useEffect, useState } from "react";

import { loadDraft } from "@/lib/idb";
import { loadReport, type TaskSummary } from "@/lib/load-reports";
import { practiceFor } from "@/lib/organizer";
import type { Profile } from "@/lib/professions";
import type { Task } from "@/lib/types";

export function RoleHome({
  profile,
  name,
  companion,
  change,
  reviewer,
  callNumber,
}: {
  profile: Profile;
  name: string;
  companion: string;
  change: (value: "Mira" | "Arin") => void;
  reviewer?: boolean;
  callNumber?: string;
}) {
  const guest = useContext(GuestPractice);
  const pack = practiceFor(profile.profession, guest);
  const [task, set] = useState<TaskSummary>();

  useEffect(() => {
    let current = 0;
    let waiting = false;
    let checking = false;
    async function refresh() {
      if (checking) return;
      checking = true;
      const run = ++current;
      const request = loadReport(pack.id, true).catch(() => undefined);
      const draft = await loadDraft<Task>(pack.id).catch(() => undefined);
      if (run !== current) return;
      if (run === 1 && draft?.packVersion === pack.version) set(draft);
      const remote = await request;
      checking = false;
      if (remote === undefined && run > 1) return;
      if (run !== current) return;
      const latest =
        remote && remote.sharedVersion !== draft?.sharedVersion
          ? remote
          : draft;
      if (latest?.packVersion === pack.version) {
        waiting = !guest && latest.state === "Expert Review";
        set(latest);
      }
    }
    void refresh();
    const timer = window.setInterval(() => {
      if (waiting && !document.hidden && navigator.onLine) void refresh();
    }, 15000);
    window.addEventListener("focus", refresh);
    return () => {
      current++;
      window.clearInterval(timer);
      window.removeEventListener("focus", refresh);
    };
  }, [pack, guest]);
  const done = pack.steps.filter(
    (s) => task?.stepStatus[s.id] === "completed",
  ).length;
  const next =
    pack.steps.find((s) => s.id === task?.currentStepId) ?? pack.steps[0];
  const closed = task?.state === "Reviewed" || task?.state === "Expert Review";
  const ready = done === pack.steps.length;
  const action = closed
    ? "View report"
    : ready
      ? "Review report"
      : task?.changeRequest
        ? "Fix observation"
        : task
          ? "Continue"
          : "Start";
  return (
    <Workspace
      name={profile.displayName || name}
      profession={profile.profession}
      companion={companion}
      change={change}
      label={pack.synthetic ? "Practice task" : "Organizer task"}
      title={pack.title}
      status={
        task?.state === "Reviewed"
          ? "Approved"
          : closed
            ? "Submitted"
            : task?.changeRequest
              ? "Changes requested"
              : ready
                ? "Ready to submit"
                : undefined
      }
      description={
        closed
          ? task?.state === "Reviewed"
            ? task.reviewer.remarks
              ? task.reviewer.name + " · " + task.reviewer.remarks
              : "Review complete"
            : guest ? "Practice report saved. Only this guest session can see it." : "Submitted for expert review"
          : task?.changeRequest?.note ||
            (ready
              ? "Check your observations and evidence before submitting."
              : next.instruction)
      }
      action={closed || ready ? action : action + " with " + companion}
      link={(cta) => (
        <Link className="space-action" href="/app/copilot">
          {cta}
        </Link>
      )}
      steps={pack.steps}
      progress={task?.stepStatus}
      current={closed || ready ? undefined : next.id}
    >
      <Link prefetch={false} href="/app/organizer">All task packs</Link>
      <Link prefetch={false} href="/app?view=previous">
        {profile.profession === "Doctor"
          ? "Clinical case notes"
          : profile.profession === "Maintenance technician"
            ? "Equipment inspections"
            : "Previous handovers"}
      </Link>
      {reviewer && <Link prefetch={false} href="/app/review">Review inbox</Link>}
      {callNumber && <a href={"tel:" + callNumber}>Call copilot</a>}
      <details>
        <summary>More options</summary>
        <div>
          <Link prefetch={false} href="/app/settings">Settings</Link>
          <Link prefetch={false} href="/app/evaluation">Voice lab</Link>
          <Link prefetch={false} href="/app/audit">Audit trail</Link>
        </div>
      </details>
    </Workspace>
  );
}
