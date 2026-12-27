import "server-only";
import { createHmac, randomBytes, timingSafeEqual } from "crypto";
import { cookies } from "next/headers";
import { createSession, hasSession, revokeSession } from "./session-store";

export const lifetime = 60 * 60 * 24 * 7;
type Session = {
  id: string;
  name: string;
  verifiedEmail?: string;
  issued: number;
  expires: number;
  sid: string;
};
function sign(value: string) {
  const secret = process.env.KARYA_SESSION_SECRET;
  if (!secret || secret.length < 32)
    throw new Error("Account storage is unavailable");
  return createHmac("sha256", secret)
    .update("karya-session-v1/" + value)
    .digest("hex");
}
export async function startSession(
  id: string,
  name: string,
  verifiedEmail?: string,
) {
  const issued = Date.now();
  const sid = randomBytes(32).toString("hex");
  await createSession(sid, issued + lifetime * 1000);
  const payload = Buffer.from(
    JSON.stringify({
      id,
      name,
      verifiedEmail,
      issued,
      expires: issued + lifetime * 1000,
      sid,
    }),
  ).toString("base64url");
  (await cookies()).set("worker_space", id, {
    secure: process.env.NODE_ENV === "production",
    sameSite: "lax",
    path: "/",
    maxAge: lifetime,
  });
  (await cookies()).set("worker_session", payload + "." + sign(payload), {
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    sameSite: "lax",
    path: "/",
    maxAge: lifetime,
  });
}
export async function currentWorker(): Promise<Session | null> {
  const token = (await cookies()).get("worker_session")?.value;
  if (!token || token.length > 4096 || (process.env.KARYA_SESSION_SECRET?.length ?? 0) < 32)
    return null;
  const [payload, mac, extra] = token.split(".");
  if (extra !== undefined) return null;
  if (
    !mac ||
    !/^[a-f0-9]{64}$/.test(mac) ||
    !timingSafeEqual(Buffer.from(mac, "hex"), Buffer.from(sign(payload), "hex"))
  )
    return null;
  try {
    const account = JSON.parse(Buffer.from(payload, "base64url").toString()) as Session;
    const now = Date.now();
    const cutoff = Number(process.env.KARYA_SESSION_NOT_BEFORE ?? 0);
    const valid = typeof account.id === "string" && /^[a-f0-9]{64}$/.test(account.id) &&
      typeof account.name === "string" && account.name.length <= 160 &&
      typeof account.sid === "string" && /^[a-f0-9]{64}$/.test(account.sid) &&
      Number.isSafeInteger(account.issued) && account.issued <= now &&
      Number.isSafeInteger(account.expires) && account.expires > now &&
      account.expires - account.issued <= lifetime * 1000 &&
      (!Number.isFinite(cutoff) || account.issued >= cutoff);
    if (!valid) return null;
    return await hasSession(account.sid, account.expires) ? account : null;
  } catch { return null; }
}

export async function endSession(): Promise<void> {
  const account = await currentWorker();
  if (account) await revokeSession(account.sid, account.expires);
  (await cookies()).delete("worker_session");
  (await cookies()).delete("worker_space");
}
