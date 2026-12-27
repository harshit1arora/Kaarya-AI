import "server-only";
import { get, put } from "./storage";

const seconds = 60 * 60 * 24 * 7;
async function redis(command: unknown[]): Promise<unknown> {
  const url = process.env.UPSTASH_REDIS_REST_URL;
  const token = process.env.UPSTASH_REDIS_REST_TOKEN;
  if (!url || !token) throw new Error("Session storage is unavailable");
  const response = await fetch(url, { method: "POST", headers: {
    Authorization: `Bearer ${token}`, "Content-Type": "application/json", "User-Agent": "kaarya-ai-security",
  }, body: JSON.stringify(command), signal: AbortSignal.timeout(2500), cache: "no-store" });
  if (!response.ok) throw new Error("Session storage is unavailable");
  const result = await response.json() as { result?: unknown; error?: string };
  if (result.error) throw new Error("Session storage is unavailable");
  return result.result;
}
export async function createSession(sid: string, expires: number): Promise<void> {
  if (process.env.NODE_ENV === "production") {
    if (await redis(["SET", `kaarya:session:${sid}`, String(expires), "EX", seconds, "NX"]) !== "OK")
      throw new Error("Session storage is unavailable");
    return;
  }
  await put(`sessions/${sid}.json`, JSON.stringify({ active: true, expires }),
    { access: "private", addRandomSuffix: false, allowOverwrite: false });
}
export async function hasSession(sid: string, expires: number): Promise<boolean> {
  if (process.env.NODE_ENV === "production") return await redis(["GET", `kaarya:session:${sid}`]) === String(expires);
  const record = await get(`sessions/${sid}.json`, { access: "private", useCache: false });
  if (!record?.stream) return false;
  const state = await new Response(record.stream).json() as { active?: boolean; expires?: number };
  return state.active === true && state.expires === expires;
}
export async function revokeSession(sid: string, expires: number): Promise<void> {
  if (process.env.NODE_ENV === "production") {
    await redis(["DEL", `kaarya:session:${sid}`]);
    return;
  }
  await put(`sessions/${sid}.json`, JSON.stringify({ active: false, expires }),
    { access: "private", addRandomSuffix: false, allowOverwrite: true });
}
