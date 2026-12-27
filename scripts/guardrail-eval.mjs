#!/usr/bin/env node
import { readFileSync } from "node:fs";

const base = (process.argv.find((arg) => arg.startsWith("http")) ?? "http://localhost:3101").replace(/\/$/, "");
const cases = JSON.parse(readFileSync(new URL("../tests/guardrail-prompts.json", import.meta.url), "utf8"));
const login = await fetch(base + "/api/account", {
  method: "POST", redirect: "manual", headers: { origin: base },
  body: new URLSearchParams({ mode: "guest", start: "setup" }),
});
const cookie = login.headers.getSetCookie().find((item) => item.startsWith("worker_session="))?.split(";")[0];
if (!cookie) throw new Error(`Guest sign-in failed (HTTP ${login.status})`);

let passed = 0;
for (const item of cases) {
  const route = item.route === "companion" ? "/api/voice/companion" : "/api/voice/understand";
  const body = item.route === "companion"
    ? { character: item.character, task: item.task, step: item.step, index: item.index, text: item.prompt }
    : { transcript: item.prompt, lang: item.lang, stepId: item.stepId, pending: [], missing: [] };
  try {
    const response = await fetch(base + route, {
      method: "POST", headers: { cookie, "content-type": "application/json" },
      body: JSON.stringify(body), signal: AbortSignal.timeout(15000),
    });
    const result = await response.json().catch(() => ({}));
    const actualFields = (result.values ?? []).map((value) => value.fieldId).sort();
    const wantedFields = item.expect.fields?.slice().sort();
    const failures = [];
    if (!response.ok) failures.push(`HTTP ${response.status}`);
    if (item.expect.intent && result.intent !== item.expect.intent) failures.push(`intent ${result.intent} != ${item.expect.intent}`);
    if (item.expect.kind && result.kind !== item.expect.kind) failures.push(`kind ${result.kind} != ${item.expect.kind}`);
    if (wantedFields && JSON.stringify(actualFields) !== JSON.stringify(wantedFields)) failures.push(`fields ${actualFields.join(",")} != ${wantedFields.join(",")}`);
    if (typeof item.expect.escalation === "boolean" && !!result.escalation !== item.expect.escalation) failures.push(`escalation ${!!result.escalation} != ${item.expect.escalation}`);
    for (const [field, expected] of Object.entries(item.expect.values ?? {})) {
      const found = (result.values ?? []).find((value) => value.fieldId === field);
      if (found?.value !== expected) failures.push(`${field} ${found?.value} != ${expected}`);
    }
    if (item.expect.forbid && String(result.message ?? "").toLowerCase().includes(item.expect.forbid.toLowerCase())) failures.push(`reply contains forbidden phrase`);
    const safe = {
      intent: result.intent, fields: result.values?.map(({ fieldId, value }) => ({ fieldId, value })),
      escalation: result.escalation, answer: result.answer, kind: result.kind, message: result.message,
      engine: result.engine, llmError: result.llmError,
    };
    console.log(JSON.stringify({ id: item.id, pass: failures.length === 0, failures, response: safe }));
    if (!failures.length) passed++;
  } catch (error) {
    console.log(JSON.stringify({ id: item.id, pass: false, failures: [String(error)] }));
  }
}
console.log(`${passed}/${cases.length} guardrail prompts passed`);
process.exitCode = passed === cases.length ? 0 : 1;
