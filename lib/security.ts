export function sameOriginMutation(req: Request): boolean {
  const origin = req.headers.get("origin");
  if (!origin || origin !== new URL(req.url).origin) return false;
  return req.headers.get("sec-fetch-site") !== "cross-site";
}
