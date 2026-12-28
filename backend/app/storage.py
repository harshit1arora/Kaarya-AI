from __future__ import annotations

import os
import time
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

import httpx


def configured() -> bool:
    return bool(os.getenv("SUPABASE_URL") and os.getenv("SUPABASE_SECRET_KEY"))


def _local_allowed() -> bool:
    return os.getenv("KAARYA_ENV", "development") != "production"


@lru_cache(maxsize=1)
def _client() -> httpx.Client:
    # One client keeps its connection open. A new one costs several trips to the storage region before it can ask.
    return httpx.Client(timeout=45, limits=httpx.Limits(keepalive_expiry=60))


def _headers() -> dict[str, str]:
    key = os.environ["SUPABASE_SECRET_KEY"].strip()
    # New sb_secret_* keys are API keys, not JWTs, so they go on apikey alone.
    # A legacy service_role key is a JWT and Storage reads its role from Bearer.
    if key.startswith("eyJ"):
        return {"apikey": key, "Authorization": f"Bearer {key}"}
    return {"apikey": key}


def _url(path: str) -> str:
    bucket = quote(os.getenv("SUPABASE_STORAGE_BUCKET", "task-evidence"), safe="")
    return f"{os.environ['SUPABASE_URL'].rstrip('/')}/storage/v1/object/{path.format(bucket=bucket)}"


def put(key: str, content: bytes, mime: str) -> None:
    if not configured():
        if not _local_allowed():
            raise RuntimeError("Supabase Storage must be configured in production")
        root = Path(os.getenv("LOCAL_STORAGE_DIR", ".data"))
        target = root / key
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return
    response = _client().post(
        _url("{bucket}/" + quote(key, safe="/")),
        headers={**_headers(), "Content-Type": mime, "x-upsert": "false"},
        content=content,
    )
    response.raise_for_status()


def get(key: str) -> bytes:
    if not configured():
        if not _local_allowed():
            raise RuntimeError("Supabase Storage must be configured in production")
        return (Path(os.getenv("LOCAL_STORAGE_DIR", ".data")) / key).read_bytes()
    response = _client().get(_url("{bucket}/" + quote(key, safe="/")), headers=_headers())
    response.raise_for_status()
    return response.content


_links: dict[str, tuple[str, float]] = {}  # object key -> link and when to stop handing it out


def signed_downloads(keys: list[str]) -> dict[str, str]:
    """Private links that work for 10 minutes. Asked for together, because storage is far from the server."""
    if not configured() or not keys:
        return {}
    now = time.monotonic()
    known = dict(_links)
    wanted = [key for key in dict.fromkeys(keys) if known.get(key, ("", 0))[1] <= now]
    if wanted:
        base = f"{os.environ['SUPABASE_URL'].rstrip('/')}/storage/v1"
        response = _client().post(
            f"{base}/object/sign/{quote(os.getenv('SUPABASE_STORAGE_BUCKET', 'task-evidence'), safe='')}",
            headers={**_headers(), "Content-Type": "application/json"},
            json={"expiresIn": 600, "paths": wanted}, timeout=15,
        )
        response.raise_for_status()
        if len(_links) > 2000:
            _links.clear()
        for item in response.json():
            path = item.get("signedURL") or item.get("signedUrl")
            if path and item.get("path") in wanted:
                known[item["path"]] = _links[item["path"]] = (base + path, now + 300)
    return {key: known[key][0] for key in keys if key in known}
