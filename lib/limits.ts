// Instance-local backstop. Use an edge quota across instances in production.
import { createHash } from "node:crypto";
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
export async function sharedAllowed(key: string, max: number): Promise<boolean> {
  if (process.env.NODE_ENV !== "production") return allowed(key, max);
  const endpoint = process.env.UPSTASH_REDIS_REST_URL;
  const token = process.env.UPSTASH_REDIS_REST_TOKEN;
  if (!endpoint || !token) return false;
  const bucket = "kaarya:limit:" + createHash("sha256").update(key).digest("hex");
  const script = "local n=redis.call('INCR',KEYS[1]); if n==1 then redis.call('EXPIRE',KEYS[1],60) end; return n";
  try {
    const response = await fetch(endpoint, {
      method: "POST", headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json", "User-Agent": "kaarya-ai-security" },
      body: JSON.stringify(["EVAL", script, 1, bucket]), signal: AbortSignal.timeout(2500), cache: "no-store",
    });
    if (!response.ok) return false;
    const data = await response.json() as { result?: number; error?: string };
    return !data.error && Number.isSafeInteger(data.result) && data.result! <= max;
  } catch { return false; }
}
export function tooLarge(req: Request, limit: number) {
  const size = Number(req.headers.get("content-length") ?? NaN);
  return !Number.isSafeInteger(size) || size < 1 || size > limit;
}
