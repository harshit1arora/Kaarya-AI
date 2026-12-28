import "server-only";
import { cookies } from "next/headers";
import { lifetime, sign, verifySession } from "./session-token";
export { lifetime };

export async function startSession(
  id: string,
  name: string,
  verifiedEmail?: string,
  guest = false,
  contact?: string,
  teamUntil?: number,
) {
  const expires = Math.min(Date.now() + lifetime * 1000, teamUntil ?? Infinity);
  const payload = Buffer.from(
    JSON.stringify({
      id,
      name,
      verifiedEmail,
      guest,
      contact,
      expires,
      teamAccess: teamUntil ? sign("team/" + process.env.KAARYA_TEMP_ADMIN) : undefined,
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
export async function currentWorker() {
  return verifySession((await cookies()).get("worker_session")?.value);
}
