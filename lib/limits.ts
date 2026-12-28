import { createHash } from "node:crypto";
import { redis, sharedStore } from "./upstash";

// Counts on this server instance only.
const windows = new Map<string, { until: number; count: number }>();
export function allowed(key: string, max: number, now = Date.now()) {
  let entry = windows.get(key);
  if (!entry || entry.until <= now) {
    if (windows.size >= 10000) {
      for (const [k, v] of windows) if (v.until <= now) windows.delete(k);
      if (windows.size >= 10000) return false;
    }
    entry = { until: now + 60000, count: 0 };
    windows.set(key, entry);
  }
  return ++entry.count <= max;
}
/** Counts across all instances when the shared store is set up. If it is down, this instance still limits. */
export async function sharedAllowed(key: string, max: number): Promise<boolean> {
  if (!allowed(key, max)) return false;
  if (!sharedStore()) return true;
  const count = "local n=redis.call('INCR',KEYS[1]) if n==1 then redis.call('EXPIRE',KEYS[1],60) end return n";
  try {
    return Number(await redis(["EVAL", count, 1, "kaarya:limit:" + createHash("sha256").update(key).digest("hex")])) <= max;
  } catch (error) { console.error("Shared limits unavailable", error); return true; }
}
export function tooLarge(req: Request, limit: number) {
  const size = Number(req.headers.get("content-length") ?? NaN);
  return !Number.isSafeInteger(size) || size < 1 || size > limit;
}
