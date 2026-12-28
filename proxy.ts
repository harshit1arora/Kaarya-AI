import { NextRequest, NextResponse } from "next/server";

import { verifySession } from "./lib/session-token";

export function proxy(request: NextRequest) {
  if (!process.env.NEXT_PUBLIC_BACKEND_URL) return NextResponse.next();
  const path = request.nextUrl.pathname;
  const worker = verifySession(request.cookies.get("worker_session")?.value);
  if (worker?.guest) {
    return path === "/app/live" || path.startsWith("/app/live/")
      ? NextResponse.redirect(new URL("/app", request.url))
      : NextResponse.next();
  }
  if (worker?.teamAccess) return NextResponse.redirect(new URL("/admin", request.url));
  if (path === "/app/live" || path.startsWith("/app/live/") ||
      path === "/app/settings" || path === "/app/profile" || path.startsWith("/app/profile/")) return NextResponse.next();
  const destination = request.nextUrl.clone();
  destination.pathname = "/app/live";
  destination.search = "";
  return NextResponse.redirect(destination);
}

export const config = { matcher: ["/app", "/app/:path*"] };
