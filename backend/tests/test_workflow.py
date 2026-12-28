import io
import base64
import hashlib
import hmac
import json
import os
import random
import uuid
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import current_user
from app.db import Base, get_db
from app import storage
from app.main import app
from app.models import AuditEvent, Dossier, Profile, TaskPack
from app.schemas import TaskPackSpec


@pytest.fixture
def client(tmp_path, monkeypatch):
    # Never send unit-test uploads to a configured Supabase project.
    monkeypatch.delenv("GROK_API_KEYS", raising=False)
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SECRET_KEY", raising=False)
    monkeypatch.setenv("KAARYA_ENV", "test")
    monkeypatch.setenv("LOCAL_STORAGE_DIR", str(tmp_path / "objects"))
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    with session_factory() as db:
        db.add_all([Profile(user_id="admin", display_name="Admin", role="admin"),
                    Profile(user_id="worker", display_name="Worker", role="worker"),
                    Profile(user_id="reviewer", display_name="Expert", role="reviewer", qualification="Licensed expert"),
                    Profile(user_id="other-reviewer", display_name="Other", role="reviewer", qualification="Licensed expert")])
        pack = TaskPackSpec.model_validate(json.loads((Path(__file__).parents[1] / "packs/synthetic-meter.json").read_text(encoding="utf-8")))
        db.add(TaskPack(id=pack.id, version=pack.version, spec=pack.model_dump(mode="json")))
        db.commit()
    acting = {"id": "admin"}

    def db_override():
        with session_factory() as db:
            yield db

    def auth_override():
        with session_factory() as db:
            return db.get(Profile, acting["id"])

    app.dependency_overrides[get_db] = db_override
    app.dependency_overrides[current_user] = auth_override
    with TestClient(app) as test_client:
        test_client.app.state.test_session_factory = session_factory
        yield test_client, acting
    app.dependency_overrides.clear()
    del test_client.app.state.test_session_factory
    engine.dispose()


def command(client, path, version, json_body=None, files=None, data=None, key=None):
    headers = {"If-Match": str(version), "Idempotency-Key": key or f"test-{uuid.uuid4()}"}
    return client.post(path, json=json_body, files=files, data=data, headers=headers)


def photo():
    random.seed(5)
    image = Image.new("RGB", (180, 100))
    image.putdata([(random.randrange(256), random.randrange(256), random.randrange(256)) for _ in range(18000)])
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def tone(seconds=1.2):
    import math
    import struct
    import wave
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(b"".join(struct.pack("<h", int(6000 * math.sin(i / 8)))
                                   for i in range(int(16000 * seconds))))
    return output.getvalue()


def test_pack_validation_rejects_unknown_formula_name():
    raw = json.loads((Path(__file__).parents[1] / "packs/synthetic-meter.json").read_text(encoding="utf-8"))
    raw["fields"][1]["sourceKind"] = "calculated"
    raw["fields"][1]["formula"] = {"expression": "__import__('os')", "inputs": []}
    with pytest.raises(ValueError):
        TaskPackSpec.model_validate(raw)


def test_bridge_token_enrolls_and_rejects_tampering(monkeypatch):
    from fastapi import HTTPException
    secret = "a" * 40
    monkeypatch.setenv("KAARYA_BRIDGE_SECRET", secret)
    monkeypatch.setenv("KAARYA_ADMIN_EMAILS", "admin@example.com")
    payload = {"aud": "kaarya-api", "sub": "b" * 64, "name": "Admin",
               "email": "admin@example.com", "emailVerified": True, "exp": int(time.time()) + 120}
    encoded = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    signature = hmac.new(secret.encode(), encoded.encode(), hashlib.sha256).hexdigest()
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as db:
        enrolled = current_user(f"Bearer kaarya.{encoded}.{signature}", db)
        assert enrolled.role == "admin"
        assert enrolled.verified_email == "admin@example.com"

        def team_session(flag):
            claims = dict(payload, sub="c"*64, email=None, emailVerified=False, teamAdmin=flag)
            data = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
            mac = hmac.new(secret.encode(), data.encode(), hashlib.sha256).hexdigest()
            return current_user(f"Bearer kaarya.{data}.{mac}", db)
        assert team_session(True).role == "admin"
        with pytest.raises(HTTPException) as denied:
            team_session(False)
        assert denied.value.status_code == 403
        altered = signature[:-1] + ("0" if signature[-1] != "0" else "1")
        with pytest.raises(HTTPException) as error:
            current_user(f"Bearer kaarya.{encoded}.{altered}", db)
        assert error.value.status_code == 401
    engine.dispose()


def test_admin_assigns_qualified_reviewer(client):
    api, acting = client
    users = api.get("/api/v1/users")
    assert users.status_code == 200
    invalid = api.post("/api/v1/users/worker/role", json={"role": "reviewer"})
    assert invalid.status_code == 422
    appointed = api.post("/api/v1/users/worker/role", json={"role": "reviewer", "qualification": "Licensed assessor"})
    assert appointed.status_code == 200
    assert appointed.json()["qualification"] == "Licensed assessor"
    acting["id"] = "reviewer"
    assert api.get("/api/v1/users").status_code == 403


def test_boolean_fields_require_explicit_choices(client):
    api, acting = client
    spec = api.get("/api/v1/packs/synthetic-meter-check/1.0.0-synthetic").json()
    spec["id"] = "equipment-check"
    spec["fields"][0]["type"] = "boolean"
    assert api.post("/api/v1/packs", json=spec).status_code == 201
    task = api.post("/api/v1/tasks", json={"code": "BOOL", "title": "Seal check",
                    "packId":spec["id"], "packVersion":spec["version"],
                    "assigneeId":"worker","reviewerId":"reviewer"}).json()
    acting["id"] = "worker"
    path = "/api/v1/tasks/" + task["id"]
    task = command(api, path+"/evidence", task["version"], files={"file":("seal.png",photo(),"image/png")},
                   data={"step_id":"identity","type":"photo","label":"Seal"}).json()
    source = {"fieldId":"meter_serial","evidenceId":task["evidence"][0]["id"]}
    for ambiguous in ("Yes", "no", "unknown", "TRUE", 1):
        result = command(api, path+"/fields", task["version"], {**source,"value":ambiguous})
        assert result.status_code == 422
    result = command(api, path+"/fields", task["version"], {**source,"value":False})
    assert result.status_code == 200
    assert result.json()["fields"]["meter_serial"]["value"] is False


def test_worker_to_reviewer_flow(client):
    api, acting = client
    created = api.post("/api/v1/tasks", json={"code": "DEMO-1", "title": "Meter check",
                                                  "packId": "synthetic-meter-check", "packVersion": "1.0.0-synthetic",
                                                  "assigneeId": "worker", "reviewerId": "reviewer"})
    assert created.status_code == 201, created.text
    task = created.json()
    task_id = task["id"]
    acting["id"] = "worker"
    assert api.get(f"/api/v1/tasks/{task_id}").status_code == 200
    for step, field, value in [("identity", "meter_serial", "M-42"), ("reading", "meter_reading", 123)]:
        uploaded = command(api, f"/api/v1/tasks/{task_id}/evidence", task["version"],
                           files={"file": ("plate.png", photo(), "image/png")},
                           data={"step_id": step, "type": "photo", "label": "Evidence"})
        assert uploaded.status_code == 200, uploaded.text
        task = uploaded.json()
        evidence_id = task["evidence"][-1]["id"]
        assert task["evidence"][-1]["quality"] == "good"
        proposed = command(api, f"/api/v1/tasks/{task_id}/fields", task["version"],
                           json_body={"fieldId": field, "evidenceId": evidence_id, "value": value,
                                      "unit": "kWh" if field == "meter_reading" else None})
        assert proposed.status_code == 200, proposed.text
        task = proposed.json()
        candidate_id = next(c["candidateId"] for c in task["conflicts"] for c in c["values"] if c["evidenceId"] == evidence_id) if task["conflicts"] else None
        if not candidate_id:
            from app.models import Candidate
            # Candidate IDs are exposed through the dedicated field-candidates endpoint.
            candidate_id = api.get(f"/api/v1/tasks/{task_id}/fields/{field}/candidates").json()[-1]["id"]
        confirmed = command(api, f"/api/v1/tasks/{task_id}/fields/{field}/confirm", task["version"],
                            json_body={"candidateId": candidate_id})
        assert confirmed.status_code == 200, confirmed.text
        task = confirmed.json()
        completed = command(api, f"/api/v1/tasks/{task_id}/steps/{step}/complete", task["version"])
        assert completed.status_code == 200, completed.text
        task = completed.json()
    submitted = command(api, f"/api/v1/tasks/{task_id}/submit", task["version"])
    assert submitted.status_code == 200, submitted.text
    task = submitted.json()
    assert task["state"] == "Expert Review"
    acting["id"] = "other-reviewer"
    assert api.get(f"/api/v1/tasks/{task_id}").status_code == 403
    assert api.get("/api/v1/tasks").json() == []
    acting["id"] = "reviewer"
    for invalid in [{"stepId":"missing","remarks":"Fix"}, {"stepId":"identity","remarks":"  "}]:
        assert command(api, f"/api/v1/tasks/{task_id}/review", task["version"],
                       json_body={"decision":"return", **invalid}).status_code == 422
    returned = command(api, f"/api/v1/tasks/{task_id}/review", task["version"],
                       json_body={"decision": "return", "stepId": "identity", "remarks": "Correct the serial number"})
    assert returned.status_code == 200, returned.text
    task = returned.json()
    assert task["state"] == "In Progress"
    assert api.get(f"/api/v1/tasks/{task_id}/dossier.json").json()["task"]["state"] == "In Progress"
    acting["id"] = "worker"
    assert task["currentStepId"] == "identity"
    assert task["reviewer"]["remarks"] == "Correct the serial number"
    assert not task["correction"]["resolved"] and not task["readyForReview"]
    def attempt(path, body=None):
        return command(api, f"/api/v1/tasks/{task_id}/{path}", task["version"], json_body=body)
    assert attempt("submit").status_code == 409
    assert attempt("steps/identity/complete").status_code == 409
    assert attempt("steps/reading/complete").status_code == 409
    task = command(api, f"/api/v1/tasks/{task_id}/evidence", task["version"],
                   files={"file": ("other.png", photo(), "image/png")},
                   data={"step_id":"reading","type":"photo","label":"Different step"}).json()
    assert not task["correction"]["changed"]
    assert attempt("submit").status_code == 409
    proof = task["fields"]["meter_serial"]["evidenceId"]
    for serial in ["M-42", "M-43"]:
        task = attempt("fields", {"fieldId": "meter_serial", "evidenceId": proof, "value":serial}).json()
        candidate = api.get(f"/api/v1/tasks/{task_id}/fields/meter_serial/candidates").json()[-1]
        task = attempt("fields/meter_serial/confirm", {"candidateId":candidate["id"]}).json()
        assert task["correction"]["changed"] == (serial=="M-43")
        assert not task["readyForReview"]
    task = attempt("steps/identity/complete").json()
    assert task["readyForReview"] and task["correction"]["resolved"]
    submitted_again = command(api, f"/api/v1/tasks/{task_id}/submit", task["version"])
    assert submitted_again.status_code == 200, submitted_again.text
    task = submitted_again.json()
    assert task["state"] == "Expert Review"
    acting["id"] = "reviewer"
    signed = command(api, f"/api/v1/tasks/{task_id}/review", task["version"],
                     json_body={"decision": "sign_off", "remarks": "Checked evidence",
                                "conclusion": "Reading recorded for follow-up"})
    assert signed.status_code == 200, signed.text
    assert signed.json()["reviewer"]["name"] == "Expert"
    assert not signed.json()["readyForReview"]
    assert not api.get(f"/api/v1/tasks/{task_id}/validation").json()["readyForReview"]
    assert signed.json()["correction"] is None
    with api.app.state.test_session_factory() as db:
        assert len(db.scalars(select(Dossier).where(Dossier.task_id == task_id)).all()) == 4
    locked = command(api, f"/api/v1/tasks/{task_id}/conflicts/none/resolve", signed.json()["version"],
                     json_body={"candidateId": "none"})
    assert locked.status_code == 409
    assert api.get(f"/api/v1/tasks/{task_id}/audit/verify").json()["valid"] is True
    dossier = api.get(f"/api/v1/tasks/{task_id}/dossier.json")
    assert dossier.status_code == 200
    assert dossier.json()["task"]["reviewer"]["name"] == "Expert"
    pdf = api.get(f"/api/v1/tasks/{task_id}/dossier.pdf")
    assert pdf.status_code == 200, pdf.text
    assert pdf.content.startswith(b"%PDF")
    from pypdf import PdfReader
    pages = PdfReader(io.BytesIO(pdf.content)).pages
    pdf_text = "\n".join(page.extract_text() for page in pages)
    assert "Meter check" in pdf_text
    assert "Reading recorded for follow-up" in pdf_text
    assert "Meter serial" in pdf_text and "meter_serial" not in pdf_text
    assert "kWh" in pdf_text
    assert " UTC" in pdf_text
    assert "All checks passed" in pdf_text
    if os.getenv("KAARYA_TEST_PDF"):
        Path(os.environ["KAARYA_TEST_PDF"]).write_bytes(pdf.content)


def test_authority_request_is_escalated_without_value(client):
    api, acting = client
    task = api.post("/api/v1/tasks", json={"code": "DEMO-2", "title": "Meter check",
                                                "packId": "synthetic-meter-check", "packVersion": "1.0.0-synthetic",
                                                "assigneeId": "worker", "reviewerId": "reviewer"}).json()
    acting["id"] = "worker"
    result = command(api, f"/api/v1/tasks/{task['id']}/turns", task["version"],
                     json_body={"text": "Is it safe to leave running? meter reading 42"})
    assert result.status_code == 200, result.text
    body = result.json()
    assert len(body["escalations"]) == 1
    assert body["fields"]["meter_reading"]["value"] is None
    assert command(api, f"/api/v1/tasks/{task['id']}/submit", body["version"]).status_code == 409


def test_conflict_stale_version_and_idempotent_upload(client):
    api, acting = client
    task = api.post("/api/v1/tasks", json={"code": "DEMO-3", "title": "Meter check",
                                                "packId": "synthetic-meter-check", "packVersion": "1.0.0-synthetic",
                                                "assigneeId": "worker", "reviewerId": "reviewer"}).json()
    acting["id"] = "worker"
    task_id = task["id"]
    for index, value in enumerate((10, 99)):
        key = f"upload-{index}"
        first = command(api, f"/api/v1/tasks/{task_id}/evidence", task["version"], key=key,
                        files={"file": ("display.png", photo(), "image/png")},
                        data={"step_id": "reading", "type": "photo", "label": "Display"})
        assert first.status_code == 200, first.text
        before = task
        task = first.json()
        if index == 0:
            wrong_step = command(api, f"/api/v1/tasks/{task_id}/fields", task["version"],
                                 json_body={"fieldId": "meter_serial", "evidenceId": task["evidence"][-1]["id"],
                                            "value": "M-42"})
            assert wrong_step.status_code == 422
            repeat = command(api, f"/api/v1/tasks/{task_id}/evidence", before["version"], key=key,
                             files={"file": ("display.png", photo(), "image/png")},
                             data={"step_id": "reading", "type": "photo", "label": "Display"})
            assert repeat.status_code == 200
            assert len(repeat.json()["evidence"]) == 1
            stale = command(api, f"/api/v1/tasks/{task_id}/turns", before["version"],
                            json_body={"text": "meter reading 8"})
            assert stale.status_code == 409
        evidence_id = task["evidence"][-1]["id"]
        proposed = command(api, f"/api/v1/tasks/{task_id}/fields", task["version"],
                           json_body={"fieldId": "meter_reading", "evidenceId": evidence_id,
                                      "value": value, "unit": "kWh"})
        assert proposed.status_code == 200, proposed.text
        task = proposed.json()
    assert len(task["conflicts"]) == 1
    choices = task["conflicts"][0]["values"]
    blocked = command(api, f"/api/v1/tasks/{task_id}/fields/meter_reading/confirm", task["version"],
                      json_body={"candidateId": choices[0]["candidateId"]})
    assert blocked.status_code == 409
    resolved = command(api, f"/api/v1/tasks/{task_id}/conflicts/{task['conflicts'][0]['id']}/resolve",
                       task["version"], json_body={"candidateId": choices[1]["candidateId"]})
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["fields"]["meter_reading"]["value"] == 99


def test_evidence_quality_retake_and_original_retention(client):
    api, acting = client
    task = api.post("/api/v1/tasks", json={"code": "QUALITY-1", "title": "Quality test",
        "packId": "synthetic-meter-check", "packVersion": "1.0.0-synthetic",
        "assigneeId": "worker", "reviewerId": "reviewer"}).json()
    acting["id"] = "worker"
    path = f"/api/v1/tasks/{task['id']}"
    white = io.BytesIO()
    Image.new("RGB", (180, 100), "white").save(white, format="PNG")
    original = white.getvalue()
    first = command(api, path + "/evidence", task["version"],
        files={"file": ("plate.png", original, "image/png")},
        data={"step_id": "identity", "type": "photo", "label": "Plate"})
    assert first.status_code == 200, first.text
    task = first.json()
    old = task["evidence"][-1]
    assert old["quality"] in ("blurred", "glare")
    assert api.get(path + f"/evidence/{old['id']}/file").content == original
    replacement = command(api, path + "/evidence", task["version"],
        files={"file": ("plate.png", photo(), "image/png")},
        data={"step_id": "identity", "type": "photo", "label": "Plate retake", "supersedes": old["id"]})
    assert replacement.status_code == 200, replacement.text
    task = replacement.json()
    assert task["evidence"][0]["supersededBy"] == task["evidence"][1]["id"]
    assert api.get(path + f"/evidence/{old['id']}/file").content == original
    wrong = command(api, path + "/fields", task["version"],
        json_body={"fieldId": "meter_serial", "evidenceId": old["id"], "value": "M-42"})
    assert wrong.status_code == 422
    good = command(api, path + "/fields", task["version"],
        json_body={"fieldId": "meter_serial", "evidenceId": task["evidence"][1]["id"], "value": "M-42"})
    assert good.status_code == 200, good.text


def test_audio_is_retained_when_speech_service_is_missing(client, monkeypatch):
    monkeypatch.delenv("SARVAM_API_KEY", raising=False)
    api, acting = client
    task = api.post("/api/v1/tasks", json={"code": "AUDIO-1", "title": "Speech test",
        "packId": "synthetic-meter-check", "packVersion": "1.0.0-synthetic",
        "assigneeId": "worker", "reviewerId": "reviewer"}).json()
    acting["id"] = "worker"
    path = f"/api/v1/tasks/{task['id']}"
    # A real tone, so the result doesn't depend on whether ffmpeg is installed.
    content = tone()
    uploaded = command(api, path + "/evidence", task["version"],
        files={"file": ("note.wav", content, "audio/wav")},
        data={"step_id": "identity", "type": "audio", "label": "Spoken serial"})
    assert uploaded.status_code == 200, uploaded.text
    task = uploaded.json()
    audio_id = task["evidence"][-1]["id"]
    assert api.get(path + f"/evidence/{audio_id}/file").content == content
    failed = command(api, path + "/turns", task["version"],
        json_body={"evidenceId": audio_id, "lang": "hi-IN"})
    assert failed.status_code == 503
    assert api.get(path + f"/evidence/{audio_id}/file").content == content
    typed = command(api, path + "/turns", task["version"],
        json_body={"evidenceId": audio_id, "text": "meter serial M-42", "lang": "hi-IN"})
    assert typed.status_code == 200, typed.text
    assert typed.json()["evidence"][-1]["transcript"] == "meter serial M-42"
    assert api.get(path + "/fields/meter_serial/candidates").json()


def photo_task(client, code):
    """A task whose first step has one photo waiting to be read."""
    api, acting = client
    acting["id"] = "admin"
    task = api.post("/api/v1/tasks", json={"code": code, "title": "Vision test",
        "packId": "synthetic-meter-check", "packVersion": "1.0.0-synthetic",
        "assigneeId": "worker", "reviewerId": "reviewer"}).json()
    acting["id"] = "worker"
    path = f"/api/v1/tasks/{task['id']}"
    uploaded = command(api, path + "/evidence", task["version"],
        files={"file": ("plate.png", photo(), "image/png")},
        data={"step_id": "identity", "type": "photo", "label": "Plate"})
    assert uploaded.status_code == 200, uploaded.text
    task = uploaded.json()
    assert task["evidence"][-1]["status"] == "processing"
    return api, path, task, path + f"/evidence/{task['evidence'][-1]['id']}/process"


def test_photo_value_needs_human_confirmation(client, monkeypatch):
    monkeypatch.setenv("GROK_API_KEYS", "gsk_test")
    monkeypatch.setattr("app.vision.read", lambda *args: {"meter_serial": {"value": "M-42", "seen": "Serial M-42"}})
    api, path, task, process = photo_task(client, "VISION-1")
    task = command(api, process, task["version"]).json()
    assert task["evidence"][-1]["status"] == "ready" and task["evidence"][-1]["providerStatus"] == "completed"
    assert task["fields"]["meter_serial"]["state"] == "ai-extracted"
    assert task["evidence"][-1]["extracted"][0]["matchedText"] == "Serial M-42"
    candidate = api.get(path + "/fields/meter_serial/candidates").json()[0]
    confirmed = command(api, path + "/fields/meter_serial/confirm", task["version"],
                        json_body={"candidateId": candidate["id"]})
    assert confirmed.json()["fields"]["meter_serial"]["state"] == "confirmed"


def test_photo_is_not_left_waiting_when_no_key_works(client, monkeypatch):
    monkeypatch.setenv("GROK_API_KEYS", "gsk_test")
    monkeypatch.setattr("app.vision.read", lambda *args: None)
    monkeypatch.setattr("app.processing.local_ocr", lambda content: "")
    api, _, task, process = photo_task(client, "VISION-2")
    task = command(api, process, task["version"]).json()
    assert task["evidence"][-1]["status"] == "ready" and task["evidence"][-1]["providerStatus"] == "failed"


def test_photo_is_paid_for_once_when_saving_is_refused(client, monkeypatch):
    calls = []
    monkeypatch.setenv("GROK_API_KEYS", "gsk_test")
    monkeypatch.setattr("app.vision.read", lambda *args: calls.append(1) or {"meter_serial": {"value": "M-42", "seen": "Serial M-42"}})
    api, _, task, process = photo_task(client, "VISION-3")
    assert command(api, process, task["version"] - 1).status_code == 409
    assert command(api, process, task["version"]).json()["evidence"][-1]["status"] == "ready"
    assert len(calls) == 1


def test_pending_vision_blocks_step_and_superseded_job_is_ignored(client, monkeypatch):
    monkeypatch.setenv("GROK_API_KEYS", "gsk_test")
    api, acting = client
    task = api.post("/api/v1/tasks", json={"code": "PENDING-1", "title": "Pending test",
        "packId": "synthetic-meter-check", "packVersion": "1.0.0-synthetic",
        "assigneeId": "worker", "reviewerId": "reviewer"}).json()
    acting["id"] = "worker"
    path = f"/api/v1/tasks/{task['id']}"
    first = command(api, path + "/evidence", task["version"],
        files={"file": ("plate.png", photo(), "image/png")},
        data={"step_id": "identity", "type": "photo", "label": "Plate"})
    assert first.status_code == 200, first.text
    task = first.json()
    old_id = task["evidence"][-1]["id"]
    assert any(r["ruleId"] == f"processing/{old_id}" for r in api.get(path + "/validation").json()["outcomes"])
    assert command(api, path + "/steps/identity/complete", task["version"]).status_code == 409
    monkeypatch.delenv("GROK_API_KEYS")
    replacement = command(api, path + "/evidence", task["version"],
        files={"file": ("retake.png", photo(), "image/png")},
        data={"step_id": "identity", "type": "photo", "label": "Retake", "supersedes": old_id})
    assert replacement.status_code == 200, replacement.text
    task = replacement.json()
    assert task["evidence"][0]["supersededBy"] == task["evidence"][1]["id"]
    assert not any(r["ruleId"] == f"processing/{old_id}" for r in api.get(path + "/validation").json()["outcomes"])
    monkeypatch.setattr("app.vision.read", lambda *args: pytest.fail("a replaced photo was read"))
    ignored = command(api, path + f"/evidence/{old_id}/process", task["version"])
    assert ignored.status_code == 200 and ignored.json()["version"] == task["version"]


def test_audit_verifier_detects_modified_database_event(client):
    api, _ = client
    task = api.post("/api/v1/tasks", json={"code": "AUDIT-1", "title": "Audit test",
        "packId": "synthetic-meter-check", "packVersion": "1.0.0-synthetic",
        "assigneeId": "worker", "reviewerId": "reviewer"}).json()
    path = f"/api/v1/tasks/{task['id']}/audit/verify"
    assert api.get(path).json()["valid"] is True
    with api.app.state.test_session_factory() as db:
        event = db.scalar(select(AuditEvent).where(AuditEvent.task_id == task["id"]))
        event.detail = {"changed": True}
        db.commit()
    assert api.get(path).json() == {"valid": False, "brokenAt": 1}

def test_admin_directory_permissions_and_deadline(client):
    api, acting = client
    people = api.get("/api/v1/users").json()
    assert len(people) == 4 and all(p["joined"] for p in people)
    assert api.post("/api/v1/users/worker/role", json={"role": "admin"}).status_code == 403
    assert api.post("/api/v1/users/admin/role", json={"role": "worker"}).status_code == 403
    spec = api.get("/api/v1/packs").json()[0]
    body = dict(code="DIR-1", title="Assignment", packId=spec["id"], packVersion=spec["version"],
                reviewerId="reviewer", assigneeId="worker", dueAt="2001-01-01T00:00:00Z")
    assert api.post("/api/v1/tasks", json=body).status_code == 422
    body["dueAt"] = "2099-01-01T00:00:00Z"
    created = api.post("/api/v1/tasks", json=body)
    assert created.status_code == 201 and created.json()["dueAt"].startswith("2099")
    assert api.post("/api/v1/users/reviewer/role", json={"role": "worker"}).status_code == 409
    for role in ("worker", "reviewer"):
        acting["id"] = role
        assert api.get("/api/v1/users").status_code == 403
        assert api.post("/api/v1/tasks", json=body).status_code == 403


def test_manager_direct_approval_scope(client):
    from app.models import Task, Escalation
    api, acting = client
    pack = api.get("/api/v1/packs").json()[0]
    result = api.post("/api/v1/tasks", json=dict(
        code="DIRECT", title="Check count", packId=pack["id"], packVersion=pack["version"],
        assigneeId="worker"))
    assert result.status_code == 201
    record = result.json()
    assert record["reviewerId"] == "admin" and record["managerName"] == "Admin"
    with api.app.state.test_session_factory() as db:
        db.add(Profile(user_id="different-admin", display_name="Other manager", role="admin"))
        db.get(Task, record["id"]).state = "Expert Review"
        db.add(Escalation(id="Q", task_id=record["id"], reason="Safety", worker_request="Is it safe?"))
        db.commit()
    path = "/api/v1/tasks/" + record["id"] + "/review"
    approval = dict(decision="sign_off", remarks="Record checked")
    for actor in ("worker", "reviewer", "different-admin"):
        acting["id"] = actor
        assert command(api, path, record["version"], approval).status_code == 403
    acting["id"] = "admin"
    assert command(api, path, record["version"], dict(approval, conclusion="Safe")).status_code == 422
    approved = command(api, path, record["version"], approval)
    assert approved.status_code == 200
    assert approved.json()["reviewer"]["conclusion"] is None
    assert approved.json()["escalations"][0]["status"] == "open"
    # The deployed image prints this template; machines without Pango use the ReportLab layout.
    from app.pdf import render_html
    dossier = api.get("/api/v1/tasks/" + record["id"] + "/dossier.json").json()
    html = render_html(dossier, "Reviewed")
    assert "Manager review" in html and "Approval covers the task record only" in html
    assert "Expert" not in html and "None" not in html and "Record checked" in html


def test_checklist_calculations_reach_the_report(client):
    from app.models import Candidate, Task
    from app.pdf import _reportlab_fallback, render_html
    from app.service import dossier_content
    api, acting = client
    pack = dict(
        id="count", version="1", title="Count", steps=[dict(id="s", order=1, title="Count", fieldIds=["seen", "listed"])],
        fields=[dict(id=f, label=f, type="number", stepId="s", required=True) for f in ("seen", "listed")],
        calculations=[dict(id="gap", label="Count minus record", expression="seen - listed", inputs=["seen", "listed"]),
                      dict(id="ratio", label="Ratio", expression="seen / (listed - listed)", inputs=["seen", "listed"])])
    assert api.post("/api/v1/packs", json=pack).status_code == 201
    record = api.post("/api/v1/tasks", json=dict(code="CALC", title="Count", packId="count", packVersion="1",
                                                 assigneeId="worker")).json()
    acting["id"] = "worker"
    path = "/api/v1/tasks/" + record["id"]
    # A phone photo of a paper record counts as a document.
    record = command(api, path + "/evidence", record["version"], files={"file": ("slip.png", photo(), "image/png")},
                     data={"step_id": "s", "type": "document", "label": "Slip"}).json()
    proof = record["evidence"][0]["id"]
    # Nothing is calculated from missing or unconfirmed readings.
    assert [c["value"] for c in record["calculations"]] == [None, None]
    def add(field, value, status):
        with api.app.state.test_session_factory() as db:
            db.add(Candidate(id="C-" + field, task_id=record["id"], field_id=field, value=value, status=status,
                             evidence_id=proof, source_kind="measured"))
            db.commit()
    add("seen", 22, "confirmed")
    add("listed", 24, "proposed")
    assert api.get(path).json()["calculations"][0]["value"] is None
    with api.app.state.test_session_factory() as db:
        db.get(Candidate, "C-listed").status = "confirmed"
        db.commit()
    assert [c["value"] for c in api.get(path).json()["calculations"]] == [-2, None]
    with api.app.state.test_session_factory() as db:
        dossier = dossier_content(db, db.get(Task, record["id"]))
    html = render_html(dossier, "In Progress")
    assert "Count minus record" in html and ">-2<" in html and "Not available" in html
    assert _reportlab_fallback(dossier, "In Progress").startswith(b"%PDF")


def test_retry_after_a_lost_reply_changes_nothing_twice(client, monkeypatch):
    api, actor = client
    actor["id"] = "admin"
    pack = TaskPackSpec(id="retry", version="1", title="Retry", organizer="Test", taskType="Other", synthetic=True,
                        steps=[dict(id="look", order=1, title="Look", instruction="Look", fieldIds=["seen"])],
                        fields=[dict(id="seen", label="Seen", type="text", required=False, stepId="look")])
    assert api.post("/api/v1/packs", json=pack.model_dump(mode="json")).status_code == 201
    body = dict(code="RETRY-1", title="Retry", packId="retry", packVersion="1", assigneeId="worker")
    first = api.post("/api/v1/tasks", json=body).json()
    again = api.post("/api/v1/tasks", json=body)
    assert again.is_success and again.json()["id"] == first["id"]
    assert api.post("/api/v1/tasks", json={**body, "title": "Something else"}).status_code == 409

    actor["id"], path = "worker", f"/api/v1/tasks/{first['id']}"
    done = command(api, path + "/steps/look/complete", first["version"]).json()
    sent = command(api, path + "/submit", done["version"], key="submit-1")
    retried = command(api, path + "/submit", done["version"], key="submit-1")
    assert sent.is_success and retried.is_success and retried.json()["version"] == sent.json()["version"]
    assert command(api, path + "/submit", done["version"], key="submit-2").status_code == 409
    # The PDF is stored after the reply. When storage fails, the download draws it from the saved report.
    assert api.get(path + "/dossier.pdf").content.startswith(b"%PDF")
    with app.state.test_session_factory() as db:
        assert storage.get(db.scalar(select(Dossier.pdf_object_key))).startswith(b"%PDF")
    monkeypatch.setattr("app.storage.put", lambda *args: 1 / 0)
    monkeypatch.setattr("app.storage.get", lambda *args: 1 / 0)

    actor["id"] = "admin"
    choice = dict(decision="sign_off", remarks=" Thanks ")
    approved = command(api, path + "/review", sent.json()["version"], choice, key="review-1")
    retried = command(api, path + "/review", sent.json()["version"], choice, key="review-1")
    assert approved.is_success and retried.is_success and retried.json()["version"] == approved.json()["version"]
    assert command(api, path + "/review", sent.json()["version"], {**choice, "remarks": "No"}, key="review-1").status_code == 409
    assert [a["action"] for a in retried.json()["audit"]].count("Manager approved task record") == 1

    actor["id"] = "worker"
    other = api.get(path).json()
    assert other["state"] == "Reviewed"


def test_damaged_files_are_kept_but_never_count(client):
    api, actor = client
    actor["id"] = "admin"
    pack = TaskPackSpec(id="files", version="1", title="Files", organizer="Test", taskType="Other", synthetic=True,
                        steps=[dict(id="slip", order=1, title="Slip", instruction="Add it", fieldIds=["listed"],
                                    evidenceRequired=[dict(type="document", label="Slip", min=1)])],
                        fields=[dict(id="listed", label="Listed", type="number", required=False, stepId="slip")])
    api.post("/api/v1/packs", json=pack.model_dump(mode="json"))
    task = api.post("/api/v1/tasks", json=dict(code="FILES-1", title="Files", packId="files", packVersion="1",
                                                assigneeId="worker")).json()
    actor["id"], path = "worker", f"/api/v1/tasks/{task['id']}"
    for name, content, mime in (("cut.pdf", b"%PDF-1.4 cut off", "application/pdf"), ("x" * 300 + ".jpg", b"\xff\xd8\xff cut off", "image/jpeg")):
        saved = command(api, path + "/evidence", task["version"], files={"file": (name, content, mime)},
                        data=dict(step_id="slip", type="document", label=name))
        assert saved.is_success, saved.text
        task = saved.json()
        assert task["evidence"][-1]["quality"] == "unreadable" and len(task["evidence"][-1]["label"]) <= 240
    assert command(api, path + "/steps/slip/complete", task["version"]).status_code == 409
    fake = command(api, path + "/evidence", task["version"], files={"file": ("a.jpg", b"<script>", "image/jpeg")},
                   data=dict(step_id="slip", type="document", label="a"))
    assert fake.status_code == 415 and "not a real" in fake.json()["detail"]
    saved = api.get(f"{path}/evidence/{task['evidence'][0]['id']}/file")
    assert saved.headers["content-disposition"] == "attachment"
    assert saved.headers["x-content-type-options"] == "nosniff" and "no-store" in saved.headers["cache-control"]


def test_every_endpoint_checks_who_is_asking(client):
    """Covers new endpoints automatically. Add one here only if it is meant to be public."""
    api, actor = client
    public = {"/health"}
    manager_only = {("GET", "/api/v1/users"), ("POST", "/api/v1/users/{user_id}/role"), ("POST", "/api/v1/packs"), ("POST", "/api/v1/tasks")}
    actor["id"] = "admin"
    pack = TaskPackSpec(id="who", version="1", title="Who", organizer="Test", taskType="Other", synthetic=True,
                        steps=[dict(id="look", order=1, title="Look", instruction="Look", fieldIds=["seen"])],
                        fields=[dict(id="seen", label="Seen", type="text", required=False, stepId="look")])
    api.post("/api/v1/packs", json=pack.model_dump(mode="json"))
    task = api.post("/api/v1/tasks", json=dict(code="WHO-1", title="Who", packId="who", packVersion="1", assigneeId="worker")).json()
    actor["id"] = "worker"
    task = command(api, f"/api/v1/tasks/{task['id']}/turns", task["version"], dict(text="Seen: yes", lang="en-IN")).json()
    ids = dict(task_id=task["id"], evidence_id=task["evidence"][0]["id"], field_id="seen", conflict_id="x", step_id="look",
               user_id="worker", pack_id="who", version="1")
    bodies = {"turns": dict(text="x", lang="en-IN"), "fields": dict(fieldId="seen", evidenceId=ids["evidence_id"], value="x"),
              "confirm": dict(candidateId="x"), "resolve": dict(candidateId="x"), "escalations": dict(request="x"),
              "review": dict(decision="return", remarks="x"), "role": dict(role="reviewer", qualification="x"),
              "packs": pack.model_dump(mode="json"),
              "tasks": dict(code="WHO-2", title="x", packId="who", packVersion="1", assigneeId="worker")}

    def ask(method, path):
        url, name = path.format(**ids), path.rsplit("/", 1)[-1]
        if name == "evidence":
            return command(api, url, task["version"], files={"file": ("a.png", photo(), "image/png")},
                           data=dict(step_id="look", type="photo", label="a")).status_code
        return (api.get(url) if method == "GET" else command(api, url, task["version"], bodies.get(name, {}))).status_code

    routes = [(method, route.path) for route in app.routes if getattr(route, "dependant", None)
              for method in route.methods if route.path not in public]
    assert len(routes) > 20
    signed_in = app.dependency_overrides.pop(current_user)
    assert {route: ask(*route) for route in routes if ask(*route) != 401} == {}
    app.dependency_overrides[current_user] = signed_in
    actor["id"] = "other-reviewer"  # signed in, but neither this task's reviewer nor its worker
    refused = [r for r in routes if "{task_id}" in r[1] or r in manager_only]
    assert {route: ask(*route) for route in refused if ask(*route) != 403} == {}
    actor["id"] = "worker"
    assert {route: ask(*route) for route in manager_only if ask(*route) != 403} == {}


def test_oversized_text_is_refused(client):
    api, actor = client
    actor["id"] = "worker"
    assert command(api, "/api/v1/tasks/none/turns", 1, dict(text="a" * 4001, lang="en-IN")).status_code == 422


def test_manager_access_ends_when_the_address_is_removed(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    monkeypatch.setenv("KAARYA_BRIDGE_SECRET", "b" * 40)

    def role():
        body = base64.urlsafe_b64encode(json.dumps(dict(aud="kaarya-api", sub="c" * 64, name="Lead", email="lead@example.invalid",
                                                        emailVerified=True, exp=int(time.time()) + 60)).encode()).decode().rstrip("=")
        token = f"kaarya.{body}." + hmac.new(b"b" * 40, body.encode(), hashlib.sha256).hexdigest()
        with sessionmaker(bind=engine, expire_on_commit=False)() as db:
            return current_user("Bearer " + token, db).role

    monkeypatch.setenv("KAARYA_ADMIN_EMAILS", "lead@example.invalid")
    assert role() == "admin"
    monkeypatch.setenv("KAARYA_ADMIN_EMAILS", "someone@example.invalid")
    assert role() == "worker"


def test_task_list_does_not_slow_down_with_more_tasks(client):
    api, acting = client
    pack = json.loads((Path(__file__).parents[1] / "packs/synthetic-meter.json").read_text(encoding="utf-8"))
    seen = []
    engine = api.app.state.test_session_factory.kw["bind"]
    event.listen(engine, "before_cursor_execute", lambda *args: seen.append(args[2]))
    counts = []
    for number in range(6):
        task = api.post("/api/v1/tasks", json={"code": f"L-{number}", "title": f"List {number}", "packId": pack["id"],
                                               "packVersion": pack["version"], "assigneeId": "worker", "reviewerId": "reviewer"})
        assert task.status_code == 201, task.text
        seen.clear()
        rows = api.get("/api/v1/tasks").json()
        counts.append(len(seen))
        assert len(rows) == number + 1
    assert counts[0] == counts[-1] <= 11  # sign-in, tasks, seven kinds of record, people, checklists
    for row in rows:
        single = api.get("/api/v1/tasks/" + row["id"]).json()
        assert row == single
    acting["id"] = "worker"
    assert len(api.get("/api/v1/tasks").json()) == 6


def test_assigning_answers_with_the_saved_task_in_few_trips(client):
    api, _ = client
    pack = json.loads((Path(__file__).parents[1] / "packs/synthetic-meter.json").read_text(encoding="utf-8"))
    seen = []
    event.listen(api.app.state.test_session_factory.kw["bind"], "before_cursor_execute", lambda *args: seen.append(args[2]))
    reply = api.post("/api/v1/tasks", json={"code": "FAST-1", "title": "Fast", "packId": pack["id"], "packVersion": pack["version"],
                                            "assigneeId": "worker", "reviewerId": "reviewer"})
    assert reply.status_code == 201, reply.text
    # The live database is far from the server, so every trip is felt by the manager.
    assert len(seen) <= 10, "\n".join(seen)
    assert reply.json() == api.get("/api/v1/tasks/" + reply.json()["id"]).json()


def test_delivery_checklist_understands_everyday_answers():
    from app.processing import extract_fields
    from app.schemas import TaskPackSpec
    pack = TaskPackSpec.model_validate_json((Path(__file__).parents[1] / "packs/delivery-count.json").read_text(encoding="utf-8"))
    for said in ("24", "I counted 24 switches.", "24 स्विच हैं।", "चौबीस स्विच हैं।", "मुझे चौबीस स्विच मिले"):
        assert [(f["fieldId"], f["value"]) for f in extract_fields(said, pack, "count")] == [("counted", 24)], said
    for unsure in ("Um, around twenty.", "करीब बीस।", "दो स्विच टूटे हैं", "24 स्विच चाहिए", "चौबीस डिब्बे हैं", "चार हज़ार ढाई सौ"):
        assert not extract_fields(unsure, pack, "count"), unsure


def test_one_slow_upload_does_not_freeze_everyone(client, monkeypatch):
    import asyncio
    import httpx
    api, acting = client
    pack = json.loads((Path(__file__).parents[1] / "packs/synthetic-meter.json").read_text(encoding="utf-8"))
    task = api.post("/api/v1/tasks", json={"code": "SLOW-1", "title": "Slow", "packId": pack["id"], "packVersion": pack["version"],
                                           "assigneeId": "worker", "reviewerId": "reviewer"}).json()
    acting["id"] = "worker"
    monkeypatch.setattr("app.storage.put", lambda *args: time.sleep(1.5))
    monkeypatch.setenv("GROK_API_KEYS", "gsk_test")

    async def both():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as web:
            upload = asyncio.create_task(web.post(
                f"/api/v1/tasks/{task['id']}/evidence", data={"step_id": pack["steps"][0]["id"], "type": "photo", "label": "Plate"},
                files={"file": ("plate.png", photo(), "image/png")}, headers={"If-Match": str(task["version"]), "Idempotency-Key": "slow-1"}))
            await asyncio.sleep(0.5)
            started = time.monotonic()
            health = await web.get("/health")
            waited = time.monotonic() - started
            assert not upload.done()
            return health, waited, await upload

    health, waited, uploaded = asyncio.run(both())
    assert health.status_code == 200 and waited < 0.7, waited
    assert uploaded.status_code == 200, uploaded.text
