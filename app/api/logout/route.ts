import { endSession } from "@/lib/account";
import { NextResponse } from "next/server";
export async function POST(req: Request) {
  if (req.headers.get("origin") !== new URL(req.url).origin) return new Response(null,{status:403});
  try { await endSession(); }
  catch { return new Response(null,{status:503}); }
  return NextResponse.redirect(new URL("/login",req.url),303);
}
