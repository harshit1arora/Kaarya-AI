import json

import httpx

from app import processing, storage


def test_supabase_storage_requests_and_signed_url(monkeypatch):
    monkeypatch.setattr(storage, "_links", {})
    storage._client.cache_clear()
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "sb_secret_test")
    monkeypatch.setenv("SUPABASE_STORAGE_BUCKET", "task-evidence")
    seen = []

    def respond(request):
        seen.append(request)
        assert request.headers["apikey"] == "sb_secret_test"
        assert "authorization" not in request.headers
        if "/sign/" in request.url.path:
            asked = json.loads(request.content)
            assert request.url.path.endswith("/object/sign/task-evidence") and asked["expiresIn"] == 600
            return httpx.Response(200, json=[
                {"path": path, "error": "missing", "signedURL": None} if "gone" in path else
                {"path": path, "error": None, "signedURL": f"/object/sign/task-evidence/{path.replace(' ', '%20')}?token=abc"}
                for path in asked["paths"]])
        if request.method == "GET":
            return httpx.Response(200, content=b"image-bytes")
        assert request.headers["content-type"] == "image/png"
        assert request.content == b"image-bytes"
        return httpx.Response(200, json={"Key": "stored"})

    client_type = httpx.Client
    monkeypatch.setattr(storage.httpx, "Client", lambda **kwargs: client_type(transport=httpx.MockTransport(respond)))
    storage.put("task 1/image.png", b"image-bytes", "image/png")
    assert storage.get("task 1/image.png") == b"image-bytes"
    link = "https://example.supabase.co/storage/v1/object/sign/task-evidence/{}?token=abc"
    # Every file in one request, and a missing file does not hide the others.
    assert storage.signed_downloads(["task 1/image.png", "b.png", "gone.png"]) == {
        "task 1/image.png": link.format("task%201/image.png"), "b.png": link.format("b.png")}
    assert len(seen) == 3
    storage.signed_downloads(["b.png"])
    assert len(seen) == 3  # still valid, so not asked for again
    now = storage.time.monotonic()
    monkeypatch.setattr(storage.time, "monotonic", lambda: now + 301)
    storage.signed_downloads(["b.png"])
    assert len(seen) == 4
    storage._client.cache_clear()


def test_sarvam_transcribes(monkeypatch):
    monkeypatch.setenv("SARVAM_API_KEY", "test-key")

    def respond(request):
        assert request.headers["api-subscription-key"] == "test-key"
        assert request.url.path.endswith("/speech-to-text")
        assert b"saaras:v4" in request.content
        return httpx.Response(200, json={"transcript": "meter serial M-42"})

    client_type = httpx.Client
    monkeypatch.setattr(processing.httpx, "Client", lambda **kwargs: client_type(transport=httpx.MockTransport(respond)))
    assert processing.transcribe(b"audio-bytes", "audio/webm", "hi-IN") == ("meter serial M-42", "sarvam-stt")
