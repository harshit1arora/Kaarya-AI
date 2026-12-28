import "server-only";
import { cookies } from "next/headers";
import { isRevoked, revoke } from "./revoked";
import { lifetime, sign, verifySession } from "./session-token";
export { lifetime };

export async function startSession(
  id: string,
  name: string,
  verifiedEmail?: string,
  guest = false,
  contact?: string,
  teamAdmin = false,
) {
  const expires = Date.now() + lifetime * 1000;
  const payload = Buffer.from(
    JSON.stringify({
      id,
      name,
      verifiedEmail,
      guest,
      contact,
      expires,
      teamAccess: teamAdmin ? sign("admin/" + process.env.KAARYA_ADMIN_VERIFIER) : undefined,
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
  const token = (await cookies()).get("worker_session")?.value;
  const account = verifySession(token);
  return account && !await isRevoked(token!) ? account : null;
}
export async function endSession() {
  const jar = await cookies();
  const token = jar.get("worker_session")?.value;
  const account = verifySession(token);
  // Always sign this browser out, even if the shared store cannot be told.
  if (account) await revoke(token!, account.expires).catch(error => console.error("Could not end other copies", error));
  jar.delete("worker_session");
  jar.delete("worker_space");
}
