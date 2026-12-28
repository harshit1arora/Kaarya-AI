import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";
import { sameOriginMutation } from "../lib/security";

type Reply = (command: unknown[]) => unknown;
// Load server files with their own environment and a pretend Redis.
function server(env: Record<string, string>, reply?: Reply) {
  const jar = new Map<string, string>();
  const world = { endedSessions: undefined as unknown };
  const fetch = async (_: string, init: RequestInit) => {
    if (!reply) throw new Error("No store");
    return Response.json({ result: reply(JSON.parse(String(init.body))) });
  };
  const files: Record<string, Record<string, Function>> = {};
  const load = (file: string): Record<string, Function> => files[file] ??= (() => {
    const code = ts.transpileModule(readFileSync(`lib/${file}.ts`, "utf8"),
      { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
    const exports = {};
    new Function("exports", "require", "process", "fetch", "globalThis", "console", code)(exports, (name: string) =>
      name === "server-only" ? {} : name === "next/headers" ? { cookies: async () => ({
        get: (key: string) => jar.has(key) ? { value: jar.get(key) } : undefined,
        set: (key: string, value: string) => { jar.set(key, value); }, delete: (key: string) => { jar.delete(key); } }) }
      : name.startsWith("./") ? load(name.slice(2)) : require(name),
      { env: { KARYA_SESSION_SECRET: "x".repeat(32), ...env } }, fetch, world, { error() {} });
    return exports;
  })();
  return { load, jar };
}
const store = { UPSTASH_REDIS_REST_URL: "https://redis.invalid", UPSTASH_REDIS_REST_TOKEN: "fixture" };
const id = "a".repeat(64);

test("other websites cannot use a signed-in worker's session", () => {
  const ask = (headers: Record<string, string>) =>
    sameOriginMutation(new Request("https://kaarya.invalid/api/x", { method: "POST", headers }));
  assert.ok(ask({ origin: "https://kaarya.invalid" }));
  assert.ok(!ask({}));
  assert.ok(!ask({ origin: "https://evil.invalid" }));
  assert.ok(!ask({ origin: "https://kaarya.invalid", "sec-fetch-site": "cross-site" }));
});

test("logging out ends copied cookies here and on other server instances", async () => {
  const ended = new Set<unknown>();
  const reply: Reply = ([name, key]) => name === "SET" ? (ended.add(key), "OK") : Number(ended.has(key));
  const one = server(store, reply), two = server(store, reply);
  await one.load("account").startSession(id, "Worker");
  const copy = one.jar.get("worker_session")!;
  two.jar.set("worker_session", copy);
  assert.equal((await two.load("account").currentWorker()).id, id);
  await one.load("account").endSession();
  assert.equal(one.jar.size, 0);
  assert.equal(await two.load("account").currentWorker(), null);
  assert.ok(![...ended].join().includes(copy), "the store must not hold usable sign-ins");
});

test("without a working store people stay signed in, and can still log out", async () => {
  for (const env of [{}, store]) {
    const site = server(env);
    await site.load("account").startSession(id, "Worker");
    const copy = site.jar.get("worker_session")!;
    assert.equal((await site.load("account").currentWorker()).id, id);
    await site.load("account").endSession();
    assert.equal(site.jar.size, 0);
    site.jar.set("worker_session", copy);
    assert.equal(await site.load("account").currentWorker(), null);
  }
});

test("limits are shared between instances and still apply when the store is down", async () => {
  let count = 0;
  const reply: Reply = () => ++count;
  const one = server(store, reply).load("limits"), two = server(store, reply).load("limits");
  assert.deepEqual([await one.sharedAllowed("k", 2), await two.sharedAllowed("k", 2), await one.sharedAllowed("k", 2)], [true, true, false]);
  const down = server(store).load("limits");
  assert.deepEqual([await down.sharedAllowed("k", 1), await down.sharedAllowed("k", 1)], [true, false]);
});
