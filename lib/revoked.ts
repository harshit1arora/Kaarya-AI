import "server-only";
import { createHash } from "node:crypto";
import { redis, sharedStore } from "./upstash";

// Logging out must also end copies of the cookie. Only ended sessions are listed,
// so existing sign-ins keep working and a store outage cannot lock anyone out.
const local = ((globalThis as { endedSessions?: Map<string, number> }).endedSessions ??= new Map());
const name = (token: string) => "kaarya:ended:" + createHash("sha256").update(token).digest("hex");

export async function revoke(token: string, expires: number): Promise<void> {
  const seconds = Math.ceil((expires - Date.now()) / 1000);
  if (seconds <= 0) return;
  for (const [key, until] of local) if (until <= Date.now()) local.delete(key);
  local.set(name(token), expires);
  if (sharedStore()) await redis(["SET", name(token), "1", "EX", seconds]);
}

export async function isRevoked(token: string): Promise<boolean> {
  if (local.has(name(token))) return true;
  if (!sharedStore()) return false;
  try { return await redis(["EXISTS", name(token)]) === 1; }
  catch (error) { console.error("Could not check ended sessions", error); return false; }
}
