# Security deployment checklist

Production and demo must use separate Vercel projects, storage, databases, and secrets. Set `KARYA_AUTH_MODE=verified` and `KARYA_DEMO_MODE=false` in production. Enable guest access only in the isolated demo with `KARYA_DEMO_MODE=true`. Existing password accounts require a verified identity migration before disabling legacy sign-in for their users.

Set `UPSTASH_REDIS_REST_URL` and `UPSTASH_REDIS_REST_TOKEN` in each Vercel project. Production API quotas fail closed when the shared limiter is unavailable. Do not put the token in `NEXT_PUBLIC_*` variables. Configure the Render backend's `FRONTEND_ORIGIN` to the exact production Vercel origin.

Rotate any Sarvam key that has been shared outside the server environment, along with `KARYA_SESSION_SECRET` and `KAARYA_BRIDGE_SECRET`. Update both ends of the bridge together. Set `KARYA_SESSION_NOT_BEFORE` to the current Unix time in milliseconds during incident response to invalidate older cookies. Session records also revoke copied cookies after logout. Production stores them with a seven-day Redis expiry; local development uses private storage.

Run `npm test`, `npm run typecheck`, `npm run build`, and `python -m pytest -q` from `backend/`. Test a real sign-in, logout replay, worker/reviewer access denial, upload rejection, and the live voice path in each deployed environment. Do not put secrets, raw audio, transcripts, or bearer tokens in application logs.
