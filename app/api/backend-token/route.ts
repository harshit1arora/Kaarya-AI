import { createHmac } from "crypto";
import { NextResponse } from "next/server";
import { profileFor } from "@/lib/worker-profile";
import { currentWorker } from "@/lib/account";

export const dynamic = "force-dynamic";

export async function GET(req: Request) {
  const worker = await currentWorker();
  if (!worker) return NextResponse.json({ error: "Sign in required" }, { status: 401 });
  if (worker.guest) return NextResponse.json({ error: "Practice accounts cannot access live assignments" }, { status: 403 });
  if (req.headers.get("x-workspace") !== worker.id)
    return NextResponse.json({ error: "Account changed. Reload this page." }, { status: 403 });
  const secret = process.env.KAARYA_BRIDGE_SECRET || "";
  if (secret.length < 32) {
    return NextResponse.json({ error: "Backend authentication is not configured" }, { status: 503 });
  }
  const profile = await profileFor(worker.id);
  const payload = Buffer.from(JSON.stringify({
    aud: "kaarya-api",
    sub: worker.id,
    name: profile?.displayName || worker.name,
    profession: profile?.profession,
    contact: worker.contact,
    email: worker.verifiedEmail || null,
    emailVerified: !!worker.verifiedEmail,
    teamAdmin: !!worker.teamAccess,
    exp: Math.min(Math.floor(worker.expires / 1000), Math.floor(Date.now() / 1000) + 300),
  })).toString("base64url");
  const signature = createHmac("sha256", secret).update(payload).digest("hex");
  return NextResponse.json({ token: `kaarya.${payload}.${signature}` }, {
    headers: { "Cache-Control": "private, no-store" },
  });
}
