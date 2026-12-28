import { sharedAllowed, tooLarge } from "@/lib/limits";

import { get, put } from "../../../lib/storage";
import { createHash, randomBytes, scrypt, timingSafeEqual } from "crypto";
import { promisify } from "util";
import { NextResponse } from "next/server";

import { sign } from "@/lib/session-token";
import { startSession } from "@/lib/account";

const derive = promisify(scrypt);
export async function POST(req: Request) {
  if (req.headers.get("origin") !== new URL(req.url).origin)
    return new Response(null, { status: 403 });
  if (tooLarge(req, 16000)) return new Response(null, { status: 413 });
  if ((process.env.KARYA_SESSION_SECRET?.length ?? 0) < 32)
    return new Response("Sign-in configuration unavailable", { status: 503 });
  const data = await req.formData().catch(() => null);
  if (!data) return new Response(null, { status: 400 });
  const redirect = (path: string) =>
    NextResponse.redirect(new URL(path, req.url), 303);
  if (data.get("mode") === "guest") {
    if (process.env.KARYA_DEMO_MODE === "false") return redirect("/login");
    // Only trust platform-supplied network identity on Vercel. For direct
    // development requests use a browser bucket and cap aggregate creation.
    const ip=process.env.VERCEL==="1" ? req.headers.get("x-real-ip") : null;
    const token=req.headers.get("cookie")?.match(/(?:^|;\s*)guest_limit=([a-f0-9]{32})(?:;|$)/)?.[1] ?? randomBytes(16).toString("hex");
    const bucket=createHash("sha256").update(ip || token).digest("hex");
    if (!await sharedAllowed("guest:"+bucket,30) || (!ip && !await sharedAllowed("guest:unproxied",300)))
      return new Response(null,{status:429});
    function guestRedirect(path:string) {
      const response=redirect(path);
      if (!ip) response.cookies.set("guest_limit",token,{httpOnly:true,sameSite:"lax",maxAge:3600,path:"/api/account"});
      return response;
    }
    // Both entry points must collect a profession before choosing a task.
    try {
      await startSession(randomBytes(32).toString("hex"), "Guest worker", undefined, true);
      return guestRedirect("/setup");
    } catch {
      return redirect("/login?error=service");
    }
  }
  const signup = data.get("mode") === "signup";
  const email = String(data.get("email") || "")
    .trim()
    .toLowerCase();
  const password = String(data.get("password") || "");
  const name = String(data.get("name") || "").trim();
  const prefix = "/login?mode=" + (signup ? "signup" : data.get("mode")==="admin" ? "admin" : "login") + "&error=";
  if (
    !/^\S+@\S+\.\S+$/.test(email) ||
    email.length > 254 ||
    !password ||
    password.length > 256 ||
    (signup && (!name || name.length > 80 || password.length < 10))
  )
    return redirect(prefix + "fields");
  const id = createHash("sha256").update(email).digest("hex");
  if (!await sharedAllowed("account:" + id, 10)) return new Response(null, { status: 429 });
  const path = "accounts/" + id + ".json";
  let error = "";
  try {
    // Keep the manager identity stable across credential rotations. Never use
    // a self-registered account or a client-provided role to grant admin access.
    if (email === "team-admin@kaarya.test") return redirect(prefix + "credentials");
    const admin = process.env.KAARYA_ADMIN_VERIFIER;
    if (email === "admin@kaarya.test" && (admin || process.env.NODE_ENV === "production")) {
      const [salt, verifier, extra] = (admin || "").split(":");
      if (signup || data.get("mode") !== "admin" || extra !== undefined ||
          !/^[0-9a-f]{32}$/.test(salt) || !/^[0-9a-f]{128}$/.test(verifier || ""))
        return redirect(prefix + "credentials");
      const actual = (await derive(password, salt, 64)) as Buffer;
      if (!timingSafeEqual(actual, Buffer.from(verifier, "hex"))) return redirect(prefix + "credentials");
      await startSession(sign("team-admin-id"), "Team Manager", undefined, false, email, true);
      return redirect("/admin");
    }
    const result = await get(path, { access: "private", useCache: false });
    if (signup) {
      if (result) error = "exists";
      else {
        const salt = randomBytes(16).toString("hex");
        const hash = ((await derive(password, salt, 64)) as Buffer).toString(
          "hex",
        );
        try {
          await put(path, JSON.stringify({ name, salt, hash }), {
            access: "private",
            addRandomSuffix: false,
            allowOverwrite: false,
          });
        } catch (err) {
          // A concurrent create may have won since the original lookup.
          if (await get(path,{access:"private",useCache:false})) return redirect(prefix+"exists");
          throw err;
        }
        await startSession(id, name, undefined, false, email);
      }
    } else {
      const record = result?.stream
        ? await new Response(result.stream).json()
        : null;
      const hash = (await derive(password, record?.salt || id, 64)) as Buffer;
      if (record && timingSafeEqual(hash, Buffer.from(record.hash, "hex")))
        await startSession(id, record.name, undefined, false, email);
      else error = "credentials";
    }
  } catch {
    error = "service";
  }
  if (error) return redirect(prefix + error);
  return redirect(process.env.NEXT_PUBLIC_BACKEND_URL ? "/admin" : "/app");
}
