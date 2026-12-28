import { createHmac, timingSafeEqual } from "crypto";


export const lifetime = 60 * 60 * 24 * 7;
type Session = {
  id: string;
  name: string;
  verifiedEmail?: string;
  contact?: string;
  teamAccess?: string;
  guest?: boolean;
  expires: number;
};
export function sign(value: string) {
  const secret = process.env.KARYA_SESSION_SECRET;
  if (!secret || secret.length < 32)
    throw new Error("Account storage is unavailable");
  return createHmac("sha256", secret)
    .update("karya-session-v1/" + value)
    .digest("hex");
}
export function verifySession(token?: string): Session | null {
  if (!token || (process.env.KARYA_SESSION_SECRET?.length ?? 0) < 32)
    return null;
  const [payload, mac, extra] = token.split(".");
  if (extra !== undefined) return null;
  if (
    !mac ||
    !/^[a-f0-9]{64}$/.test(mac) ||
    !timingSafeEqual(Buffer.from(mac, "hex"), Buffer.from(sign(payload), "hex"))
  )
    return null;
  const account: Session = JSON.parse(
    Buffer.from(payload, "base64url").toString(),
  );
  if (account.teamAccess && (!process.env.KAARYA_ADMIN_VERIFIER ||
      account.teamAccess !== sign("admin/" + process.env.KAARYA_ADMIN_VERIFIER))) return null;
  return account.expires > Date.now() ? account : null;
}
