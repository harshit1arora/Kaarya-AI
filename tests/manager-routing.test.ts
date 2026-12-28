import { test } from "node:test";
import assert from "node:assert/strict";
import { NextRequest } from "next/server";
import { sign } from "../lib/session-token";
import { proxy } from "../proxy";

test("a manager opening any worker page goes to the console", () => {
  const before = { ...process.env };
  Object.assign(process.env, {
    KARYA_SESSION_SECRET: "test-session-secret-that-is-32-characters",
    KAARYA_ADMIN_VERIFIER: "fixture-verifier",
    NEXT_PUBLIC_BACKEND_URL: "http://localhost:8000",
  });
  try {
    const open = (path: string, extra: object) => {
      const payload = Buffer.from(
        JSON.stringify({ id: "a", name: "A", expires: Date.now() + 60000, ...extra }),
      ).toString("base64url");
      const cookie = "worker_session=" + payload + "." + sign(payload);
      const to = proxy(new NextRequest("http://localhost" + path, { headers: { cookie } })).headers.get("location");
      return to && new URL(to).pathname;
    };
    const manager = { teamAccess: sign("admin/fixture-verifier") };
    for (const path of ["/app", "/app/live", "/app/profile"]) assert.equal(open(path, manager), "/admin");
    assert.equal(open("/app/live", {}), null);
    assert.equal(open("/app/live", { guest: true }), "/app");
  } finally {
    process.env = before;
  }
});
