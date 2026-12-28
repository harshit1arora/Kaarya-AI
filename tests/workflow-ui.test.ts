import assert from "node:assert/strict";
import test from "node:test";
import {
  byNextAction,
  evidenceKinds,
  fileIssue,
  stepBlocker,
} from "../lib/workflow-ui";
import type { LiveTask, LivePack } from "../lib/live-api";

test("automatic and ambiguous attachment types respect the step", () => {
  function choices(...types: string[]) {
    return evidenceKinds({
      evidenceRequired: types.map((type) => ({ type, label: type, min: 1 })),
    } as LivePack["steps"][number]);
  }
  assert.deepEqual(choices("form", "note", "form"), ["form"]);
  assert.deepEqual(choices("document", "photo", "audio"), [
    "document",
    "photo",
  ]);
  assert.deepEqual(choices("audio"), []);
  assert.ok(fileIssue("photo", { size: 100, type: "application/pdf" }));
  for (const kind of ["form", "document"] as const) {
    assert.equal(fileIssue(kind, { size: 100, type: "image/webp" }), undefined);
    assert.ok(fileIssue(kind, { size: 100, type: "text/plain" }));
  }
  assert.ok(fileIssue("form", { size: 0, type: "image/jpeg" }));
  assert.ok(fileIssue("photo", { size: 16777217, type: "image/png" }));
  assert.equal(
    fileIssue("document", { size: 5, type: "image/jpeg" }),
    undefined,
  );
  assert.equal(
    fileIssue("form", { size: 16777216, type: "application/pdf" }),
    undefined,
  );
});

test("corrections, priority and deadlines sort ahead of closed work", () => {
  const base = { state: "Assigned", reviewer: {} };
  const tasks = [
    { ...base, id: 1, state: "Reviewed" },
    { ...base, id: 2, priority: "high", dueAt: "2028-03-02" },
    { ...base, id: 3, priority: "high", dueAt: "2028-03-01" },
    { ...base, id: 4, state: "In Progress", reviewer: { remarks: "fix" } },
    { ...base, id: 5, priority: "normal", dueAt: "2028-02-01" },
  ];
  assert.deepEqual(
    tasks.sort(byNextAction).map((t) => t.id),
    [4, 3, 2, 5, 1],
  );
});

test("step readiness explains outstanding work and ignores later steps", () => {
  const t = {
    currentStepId: "a",
    evidence: [],
    validation: [{ stepId: "b", reason: "later", result: "fail" }],
  } as unknown as LiveTask;
  assert.equal(stepBlocker(t, false, false), undefined);
  assert.match(stepBlocker(t, true, false)!, /Sync/);
  assert.match(stepBlocker(t, false, true)!, /Save/);
  t.validation.push({
    ruleId: "test",
    stepId: "a",
    reason: "Attach photo",
    result: "fail",
  });
  assert.equal(stepBlocker(t, false, false), "Attach photo");
});
