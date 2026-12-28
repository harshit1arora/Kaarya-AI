import test from "node:test";
import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { sign, verifySession } from "../lib/session-token";

test("manager sessions expire and are revoked on credential changes", () => {
  const env = { ...process.env };
  try {
    process.env.KARYA_SESSION_SECRET = randomBytes(32).toString("hex");
    process.env.KAARYA_ADMIN_VERIFIER = randomBytes(32).toString("hex");
    function token(expires: number, access?: string) {
      const payload = Buffer.from(JSON.stringify({ id: "test", expires, teamAccess: access })).toString("base64url");
      return payload + "." + sign(payload);
    }
    const access = sign("admin/" + process.env.KAARYA_ADMIN_VERIFIER);
    const admin = token(Date.now() + 60000, access);
    const worker = token(Date.now() + 60000);
    assert.ok(verifySession(admin));
    assert.equal(verifySession(token(Date.now() - 1, access)), null);
    assert.equal(verifySession(token(Date.now() + 60000, sign("team/old"))), null);
    process.env.KAARYA_ADMIN_VERIFIER = randomBytes(32).toString("hex");
    assert.equal(verifySession(admin), null);
    delete process.env.KAARYA_ADMIN_VERIFIER;
    assert.equal(verifySession(admin), null);
    assert.ok(verifySession(worker));
  } finally {
    for (const key of ["KARYA_SESSION_SECRET", "KAARYA_ADMIN_VERIFIER"]) {
      if (env[key] === undefined) delete process.env[key];
      else process.env[key] = env[key];
    }
  }
});
