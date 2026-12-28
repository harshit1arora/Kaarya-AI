# Security settings

Nothing here blocks a deployment. Missing settings only leave the protection noted below switched off.

| Setting | Where | Effect |
|---|---|---|
| `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN` | Vercel | Limits and log-outs apply across all server instances. Without them each instance counts alone, and a copied cookie can still work on another instance after log-out. |
| `KARYA_DEMO_MODE=false` | Vercel | Turns guest practice off. |
| `KARYA_SESSION_SECRET` | Vercel | Changing it signs everyone out. |
| `KAARYA_ADMIN_VERIFIER` | Vercel | Changing it changes the manager password and signs managers out. Use a long random password. |
| `KAARYA_BRIDGE_SECRET` | Vercel and Render | Must match on both. Anyone who has it can act as any user, so change both together if it is ever shared. |
| `KAARYA_ADMIN_EMAILS` | Render | Google accounts with manager access. Removing an address removes the access at the next sign-in. |

Never put a secret in a `NEXT_PUBLIC_*` variable, a commit or a group chat.
