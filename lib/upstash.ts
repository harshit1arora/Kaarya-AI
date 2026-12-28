export const sharedStore = () => !!(process.env.UPSTASH_REDIS_REST_URL && process.env.UPSTASH_REDIS_REST_TOKEN);

/** One Redis command. Throws when the store is slow or down, so callers choose their own fallback. */
export async function redis(command: unknown[]): Promise<unknown> {
  const response = await fetch(process.env.UPSTASH_REDIS_REST_URL!, {
    method: "POST", cache: "no-store", signal: AbortSignal.timeout(1500),
    headers: { Authorization: `Bearer ${process.env.UPSTASH_REDIS_REST_TOKEN}`, "Content-Type": "application/json" },
    body: JSON.stringify(command),
  });
  const reply = await response.json() as { result?: unknown; error?: string };
  if (!response.ok || reply.error) throw new Error("Shared store is unavailable");
  return reply.result;
}
