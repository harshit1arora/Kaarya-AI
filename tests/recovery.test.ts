import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import { ApiError, SIGNED_OUT, attachFile, isInterrupted, isStale, retryOnce, type LiveTask } from "../lib/live-api";

const realFetch = globalThis.fetch;
afterEach(() => { globalThis.fetch = realFetch; });
Object.defineProperty(globalThis, "navigator", { value: { onLine: true }, configurable: true });

const task = (version: number, currentStepId = "label") => ({ id: "T", version, currentStepId, evidence: [] }) as unknown as LiveTask;
const photo = { stepId: "label", type: "photo", label: "a.jpg", name: "a.jpg", file: new Blob(["x"]) };

test("errors are written for workers, not as codes", () => {
  const stale = new ApiError(409, { code: "stale_task", currentVersion: 4 });
  assert.match(stale.message, /changed somewhere else/);
  assert.ok(isStale(stale));
  assert.equal(new ApiError(401, "Invalid session").message, SIGNED_OUT);
  assert.equal(new ApiError(409, { code: "step_blocked", rules: [{ result: "fail", reason: "Need 1 usable photo item(s)" },
    { result: "pass", reason: "Fine" }] }).message, "Need 1 usable photo item(s)");
  for (const detail of [null, [{ loc: ["body"], msg: "bad" }]])
    assert.doesNotMatch(new ApiError(422, detail).message, /[{[]/);
});

test("only a missing answer counts as interrupted", () => {
  assert.ok(isInterrupted(new TypeError("Failed to fetch")));
  assert.ok(isInterrupted(new ApiError(502, null)));
  assert.ok(!isInterrupted(new ApiError(502, "Evidence storage failed; retry upload")));
  assert.ok(!isInterrupted(new ApiError(409, { code: "stale_task" })));
});

test("a refused change is not repeated", async () => {
  let calls = 0;
  await assert.rejects(retryOnce(async () => { calls++; throw new ApiError(409, "No"); }));
  assert.equal(calls, 1);
});

function server(answer: (sent: { version: string; key: string }, n: number) => Response, latest = task(5)) {
  const sent: Array<{ version: string; key: string }> = [];
  globalThis.fetch = (async (url: string, init: RequestInit = {}) => {
    if (String(url).endsWith("/backend-token")) return Response.json({ token: "t" });
    if (init.method !== "POST") return Response.json(latest);
    const headers = new Headers(init.headers);
    sent.push({ version: headers.get("If-Match")!, key: headers.get("Idempotency-Key")! });
    return answer(sent.at(-1)!, sent.length);
  }) as typeof fetch;
  return sent;
}

test("a photo is repeated with the same key when the reply is lost", async () => {
  const sent = server((_, n) => { if (n === 1) throw new TypeError("Failed to fetch"); return Response.json(task(2)); });
  assert.equal((await attachFile(task(1), photo, "key")).version, 2);
  assert.deepEqual(sent, [{ version: "1", key: "key" }, { version: "1", key: "key" }]);
});

test("a photo follows a change made elsewhere only while its step is open", async () => {
  const refuseOld = (s: { version: string }) => s.version === "5" ? Response.json(task(6)) : Response.json({ detail: { code: "stale_task" } }, { status: 409 });
  server(refuseOld);
  assert.equal((await attachFile(task(1), photo, "key")).version, 6);
  const sent = server(refuseOld, task(5, "slip"));
  await assert.rejects(attachFile(task(1), photo, "key"), isStale);
  assert.equal(sent.length, 1);
});
