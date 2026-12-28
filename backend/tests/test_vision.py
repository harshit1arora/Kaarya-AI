import io
import json

import httpx
import pytest
from PIL import Image

from app import vision
from app.schemas import FieldSpec


FOUND = {"count": {"value": 24, "seen": "Count: 24"}}


class Pack:
    fields = [FieldSpec(id="count", label="Fitting count", type="number", stepId="s"),
              FieldSpec(id="total", label="Total", type="number", stepId="s", sourceKind="calculated")]


def file(kind="PNG"):
    out = io.BytesIO()
    Image.new("RGB", (3000, 1500), "white").save(out, kind)
    return out.getvalue()


@pytest.fixture
def service(monkeypatch):
    """A pretend Groq and xAI. answers maps a key to a status, an exception or the model's text."""
    answers, asked = {}, []

    def respond(request):
        key = request.headers["authorization"].removeprefix("Bearer ")
        asked.append((key, request))
        answer = answers.get(key, '{"count": {"value": 24, "seen": "Count: 24"}}')
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, int):
            return httpx.Response(answer, headers={"retry-after": "7"}, json={"error": "no"})
        if key.startswith("gsk_"):
            return httpx.Response(200, json={"choices": [{"message": {"content": answer}}]})
        return httpx.Response(200, json={"output": [{"type": "reasoning", "summary": []}, {
            "type": "message", "content": [{"type": "output_text", "text": answer}]}]})

    real = httpx.Client
    monkeypatch.setattr(vision.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(respond), **kw))
    monkeypatch.setenv("GROK_API_KEYS", "gsk_a, gsk_b,xai-c")
    vision._resting.clear()
    clock = [1000.0]
    monkeypatch.setattr(vision.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(vision.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    answers["clock"] = clock
    yield answers, asked
    vision._resting.clear()


def read(content=None, mime="image/png"):
    return vision.read(content or file(), mime, Pack, "s")


def test_first_key_reads_the_photo(service):
    _, asked = service
    assert read() == FOUND
    assert [key for key, _ in asked] == ["gsk_a"]
    body = json.loads(asked[0][1].content)
    assert list(body["response_format"]["json_schema"]["schema"]["properties"]) == ["count"]  # never the calculated one


@pytest.mark.parametrize("failure", [401, 402, 403, 429, 400, 500, 503, httpx.ReadTimeout("slow"),
                                     httpx.ConnectError("down"), "not json", "[]"])
def test_next_key_takes_over(service, failure):
    answers, asked = service
    answers["gsk_a"] = failure
    assert read() == FOUND
    assert [key for key, _ in asked] == ["gsk_a", "gsk_b"]


def test_failed_key_goes_to_the_back_and_returns_after_its_rest(service):
    answers, asked = service
    answers["gsk_a"] = 429
    read()
    read()
    assert [key for key, _ in asked] == ["gsk_a", "gsk_b", "gsk_b"]
    answers["clock"][0] += 8  # the service asked for 7 seconds
    del answers["gsk_a"]
    read()
    assert asked[-1][0] == "gsk_a"


def test_a_different_company_is_the_last_resort(service):
    answers, asked = service
    answers.update({"gsk_a": 429, "gsk_b": 503})
    assert read() == FOUND
    key, request = asked[-1]
    assert key == "xai-c" and request.url.host == "api.grok.com" and json.loads(request.content)["store"] is False


def test_all_keys_failing_is_reported_and_keys_are_never_logged(service, caplog):
    answers, asked = service
    answers.update({"gsk_a": 401, "gsk_b": 429, "xai-c": 500})
    assert read() is None
    assert [k for k, _ in asked[:3]] == ["gsk_a", "gsk_b", "xai-c"] and len(asked) == 6  # one more round, then stop
    assert "key 1 of 3" in caplog.text and not any(k in caplog.text for k in ("gsk_", "xai-"))


def test_slow_keys_stop_before_the_app_gives_up(service, monkeypatch):
    answers, asked = service
    clock = answers["clock"]

    def slow(key, urls, schema, timeout):
        clock[0] += timeout
        asked.append((key, None))
        raise httpx.ReadTimeout("slow")

    monkeypatch.setattr(vision, "_ask", slow)
    assert read() is None and clock[0] - 1000 <= vision.TOTAL_SECONDS and len(asked) == 2


def test_waits_once_when_the_whole_account_is_at_its_limit(service, monkeypatch):
    answers, asked = service
    monkeypatch.setenv("GROK_API_KEYS", "gsk_a,gsk_b")
    answers.update({"gsk_a": 429, "gsk_b": 429})
    clock = answers["clock"]

    def sleep(seconds):
        clock[0] += seconds
        del answers["gsk_a"]

    monkeypatch.setattr(vision.time, "sleep", sleep)
    assert read() == FOUND and clock[0] == 1007
    assert [key for key, _ in asked] == ["gsk_a", "gsk_b", "gsk_a"]


def test_bad_keys_do_not_make_the_worker_wait(service):
    answers, asked = service
    answers.update({"gsk_a": 401, "gsk_b": 401, "xai-c": 400})
    assert read() is None and len(asked) == 3 and answers["clock"][0] == 1000


def test_unusable_values_are_dropped(service):
    answers, _ = service
    for wrong in ('{"count": null}', '{"count": 24}', '{"other": 5}', '{"count": {"value": 7, "seen": null}}',
                  '{"count": {"value": "24", "seen": "24"}}', '{"count": {"value": true, "seen": "yes"}}'):
        answers["gsk_a"] = wrong
        assert read() == {}


def test_pictures_are_sized_down_and_pdf_pages_become_pictures(service):
    assert read(file("PDF"), "application/pdf") == FOUND
    assert len(vision.pictures(file("PDF"), "application/pdf")) == 1
    assert read(b"broken", "application/pdf") is None


def test_unknown_keys_are_ignored(monkeypatch):
    monkeypatch.setenv("GROK_API_KEYS", ' "gsk_a",sk-ant-x\ngsk_a  xai-b ')
    assert vision.keys() == ["gsk_a", "xai-b"]
    monkeypatch.delenv("GROK_API_KEYS")
    assert vision.keys() == [] and not vision.can_read(Pack, "s")
