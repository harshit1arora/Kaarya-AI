from __future__ import annotations

import hashlib
import io
import json
import logging
import os
from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import media, processing, storage, vision, voice
from .auth import current_user, require_role
from .db import get_db, utcnow
from .models import Candidate, Conflict, Dossier, Escalation, Evidence, Message, Profile, Review, Task, TaskPack
from .rules import authority_request, evaluate, field_by_id, ready_for_review, step_digest, correction_request
from .schemas import CandidateChoice, CandidateIn, EscalationIn, ReviewIn, TaskCreate, TaskPackSpec, TurnIn, UserRoleIn
from .service import add_candidate, already_applied, audit, dossier_content, finish, get_task, iso, mutation, pack_for, task_view, task_views, uid


app = FastAPI(title="KAARYA AI backend", version="1.0.0")


@app.middleware("http")
async def protect(request, call_next):
    # The largest valid request is a 16 MiB file and its form fields.
    if int(request.headers.get("content-length") or 0) > 17 * 1024 * 1024:
        return JSONResponse({"detail": "Choose a file up to 16 MB."}, status_code=413)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "private, no-store"
    return response


# Added last so it also covers the answers above.
app.add_middleware(CORSMiddleware, allow_origins=[x.strip() for x in os.getenv("FRONTEND_ORIGIN", "http://localhost:3000").split(",")],
                   allow_credentials=False, allow_methods=["GET", "POST"], allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "If-Match"])


@app.get("/health")
def health(db: Session = Depends(get_db)):
    from sqlalchemy import text
    db.execute(text("SELECT 1"))
    if os.getenv("KAARYA_ENV") == "production" and not storage.configured():
        return JSONResponse({"status": "not_ready", "reason": "Storage is not configured"}, status_code=503)
    if os.getenv("KAARYA_ENV") == "production" and len(os.getenv("KAARYA_BRIDGE_SECRET", "")) < 32:
        return JSONResponse({"status": "not_ready", "reason": "Bridge authentication is not configured"}, status_code=503)
    return {"status": "ok", "backend": True, "speechConfigured": bool(os.getenv("SARVAM_API_KEY")),
            "photoReadingConfigured": bool(vision.keys()), "storageConfigured": storage.configured()}


@app.get("/api/v1/me")
def me(user: Profile = Depends(current_user)):
    return {"id": user.user_id, "name": user.display_name, "role": user.role,
            "qualification": user.qualification}


@app.get("/api/v1/users")
def list_users(db: Session = Depends(get_db), user: Profile = Depends(require_role("admin"))):
    return [{"id": p.user_id, "name": p.display_name, "email": p.verified_email or p.contact_email,
             "verified": bool(p.verified_email), "provider": p.provider or ("Google" if p.verified_email else "Unknown"),
             "profession": p.profession, "joined": iso(p.enrolled_at),
             "role": p.role, "qualification": p.qualification}
            for p in db.scalars(select(Profile).order_by(Profile.display_name)).all()]


@app.post("/api/v1/users/{user_id}/role")
def set_user_role(user_id: str, body: UserRoleIn, db: Session = Depends(get_db),
                  user: Profile = Depends(require_role("admin"))):
    target = db.get(Profile, user_id)
    if not target:
        raise HTTPException(404, "User must sign in once before assigning a role")
    if target.role == "admin" or body.role == "admin":
        raise HTTPException(403, "Admin access is managed by the project owner")
    if target.role != body.role and db.scalar(select(Task.id).where(
            ((Task.assignee_id == user_id) | (Task.reviewer_id == user_id)), Task.state != "Reviewed").limit(1)):
        raise HTTPException(409, "Finish active assignments before changing this role")
    if body.role == "reviewer" and not (body.qualification or "").strip():
        raise HTTPException(422, "Reviewer qualification is required")
    target.role = body.role
    target.qualification = body.qualification.strip() if body.role == "reviewer" and body.qualification else None
    db.commit()
    return {"id": target.user_id, "name": target.display_name, "role": target.role,
            "qualification": target.qualification}


@app.post("/api/v1/packs", status_code=201)
def import_pack(pack: TaskPackSpec, db: Session = Depends(get_db), user: Profile = Depends(require_role("admin"))):
    if db.get(TaskPack, (pack.id, pack.version)):
        raise HTTPException(409, "Pack version already exists; publish a new version")
    db.add(TaskPack(id=pack.id, version=pack.version, spec=pack.model_dump(mode="json")))
    db.commit()
    return {"id": pack.id, "version": pack.version}


@app.get("/api/v1/packs")
def list_packs(db: Session = Depends(get_db), user: Profile = Depends(current_user)):
    return [{"id": p.id, "version": p.version, "title": p.spec["title"], "taskType": p.spec.get("taskType", ""), "synthetic": p.spec.get("synthetic", False)}
            for p in db.scalars(select(TaskPack)).all()]


@app.get("/api/v1/packs/{pack_id}/{version}")
def get_pack(pack_id: str, version: str, db: Session = Depends(get_db), user: Profile = Depends(current_user)):
    pack = db.get(TaskPack, (pack_id, version))
    if not pack:
        raise HTTPException(404, "Pack version not found")
    return pack.spec


@app.post("/api/v1/tasks", status_code=201)
def create_task(body: TaskCreate, db: Session = Depends(get_db), user: Profile = Depends(require_role("admin"))):
    if not body.code.strip() or not body.title.strip() or len(body.site) > 200 or len(body.location) > 200:
        raise HTTPException(422, "Check the task code, title and site")
    if body.dueAt and body.dueAt <= utcnow():
        raise HTTPException(422, "Choose a future deadline")
    pack_row = db.get(TaskPack, (body.packId, body.packVersion))
    if not pack_row:
        raise HTTPException(404, "Pack version not found")
    assignee = db.get(Profile, body.assigneeId)
    reviewer = user if body.reviewerId is None else db.get(Profile, body.reviewerId)
    if not assignee or assignee.role != "worker":
        raise HTTPException(422, "Assignee must be an enrolled worker")
    if body.reviewerId is not None and (not reviewer or reviewer.role != "reviewer" or not reviewer.qualification):
        raise HTTPException(422, "Reviewer must have an enrolled qualification")
    existing = db.scalar(select(Task).where(Task.code == body.code))
    if existing:
        # The manager's screen keeps its code when a reply is lost, so trying again must not fail or assign twice.
        if (existing.title, existing.pack_id, existing.pack_version, existing.assignee_id, existing.reviewer_id) == (
                body.title, body.packId, body.packVersion, body.assigneeId, reviewer.user_id):
            return task_view(db, existing)
        raise HTTPException(409, "Task code already exists")
    pack = TaskPackSpec.model_validate(pack_row.spec)
    steps = sorted(pack.steps, key=lambda s: s.order)
    task = Task(id=uid("T"), code=body.code, title=body.title, pack_id=body.packId,
                pack_version=body.packVersion, assignee_id=body.assigneeId, reviewer_id=reviewer.user_id, site=body.site,
                location=body.location, priority=body.priority, due_at=body.dueAt, current_step_id=steps[0].id,
                step_status={s.id: "not-started" for s in steps}, synthetic=pack.synthetic,
                # Known to be empty, so the reply does not ask the database for each one.
                evidence=[], candidates=[], conflicts=[], escalations=[], messages=[], reviews=[])
    db.add(task)
    try:
        db.flush()
    except IntegrityError:
        raise HTTPException(409, "Task code already exists") from None
    audit(db, task, user, "Task assigned", {"assigneeId": assignee.user_id,
                                            "reviewerId": reviewer.user_id, "packVersion": pack.version})
    db.commit()
    return task_view(db, task)


@app.get("/api/v1/tasks")
def list_tasks(db: Session = Depends(get_db), user: Profile = Depends(current_user)):
    query = select(Task).order_by(Task.updated_at.desc())
    if user.role == "worker":
        query = query.where(Task.assignee_id == user.user_id)
    elif user.role == "reviewer":
        query = query.where(Task.reviewer_id == user.user_id)
    return task_views(db, query)


@app.get("/api/v1/tasks/versions")
def task_versions(db: Session = Depends(get_db), user: Profile = Depends(current_user)):
    """Cheap poll target: lets each screen refetch only the tasks someone else changed."""
    query = select(Task.id, Task.version, Task.state, Task.updated_at)
    if user.role == "worker":
        query = query.where(Task.assignee_id == user.user_id)
    elif user.role == "reviewer":
        query = query.where(Task.reviewer_id == user.user_id)
    return [{"id": row.id, "version": row.version, "state": row.state, "updatedAt": iso(row.updated_at)}
            for row in db.execute(query).all()]


@app.get("/api/v1/tasks/{task_id}")
def read_task(task_id: str, db: Session = Depends(get_db), user: Profile = Depends(current_user)):
    return task_view(db, get_task(db, task_id, user))


def _headers(idempotency_key: str | None, if_match: str | None) -> tuple[str | None, int | None]:
    try:
        return idempotency_key, int(if_match) if if_match is not None else None
    except ValueError:
        raise HTTPException(400, "If-Match must be a numeric task version") from None


# Not async: this waits on storage and the reading service, which would freeze the server for everyone else.
@app.post("/api/v1/tasks/{task_id}/evidence")
def upload_evidence(task_id: str, step_id: str = Form(...), type: str = Form(...), label: str = Form(...),
                    file: UploadFile = File(...), supersedes: str | None = Form(default=None),
                    idempotency_key: str | None = Header(default=None), if_match: str | None = Header(default=None),
                    db: Session = Depends(get_db), user: Profile = Depends(require_role("worker"))):
    task = get_task(db, task_id, user, write=True)
    pack = pack_for(db, task)
    if step_id not in {s.id for s in pack.steps} or type not in ("photo", "audio", "document", "form"):
        raise HTTPException(422, "Unknown step or evidence type")
    content = file.file.read(16 * 1024 * 1024 + 1)
    if not content or len(content) > 16 * 1024 * 1024:
        raise HTTPException(413, "Evidence must be 1 byte to 16 MiB")
    mime = (file.content_type or "application/octet-stream").split(";")[0].strip().lower()
    allowed = {"photo": ("image/jpeg", "image/png", "image/webp"),
               "audio": ("audio/webm", "audio/wav", "audio/mpeg", "audio/mp4"),
               "document": ("application/pdf", "image/jpeg", "image/png", "image/webp"),
               "form": ("application/pdf", "image/jpeg", "image/png", "image/webp")}
    if mime not in allowed[type]:
        raise HTTPException(415, "Unsupported media type")
    mime = media.real_type(content, mime)
    if problem := media.problem(content, mime):
        raise HTTPException(415, problem)
    label = label.strip()[:240] or "Evidence"
    key, version = _headers(idempotency_key, if_match)
    digest = hashlib.sha256(content).hexdigest()
    payload = {"step": step_id, "type": type, "label": label, "sha256": digest, "supersedes": supersedes}
    if not mutation(db, task, user, key, version, payload):
        return task_view(db, task)
    old = next((e for e in task.evidence if e.id == supersedes), None) if supersedes else None
    if supersedes and (not old or old.type != type or old.step_id != step_id or old.superseded_by):
        raise HTTPException(422, "Superseded evidence must be of the same type and step")
    quality = "unchecked"
    metrics = None
    if mime.startswith("image/"):
        try:
            metrics = processing.image_quality(content)
            quality = metrics["verdict"]
        except Exception:
            quality = "unreadable"
    elif type == "audio":
        metrics = processing.audio_quality(content)
        quality = metrics["verdict"]
    elif not processing.pdf_opens(content):
        quality = "unreadable"
    evidence_id = uid("E")
    ext = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "audio/webm": "webm",
           "audio/wav": "wav", "audio/mpeg": "mp3", "audio/mp4": "m4a", "application/pdf": "pdf"}[mime]
    object_key = f"{task.id}/{evidence_id}.{ext}"
    try:
        storage.put(object_key, content, mime)
    except Exception:
        raise HTTPException(502, "Evidence storage failed; retry upload") from None
    evidence = Evidence(id=evidence_id, task_id=task.id, step_id=step_id, type=type, label=label,
                        object_key=object_key, mime=mime, bytes=len(content), sha256=digest, status="ready",
                        quality=quality, quality_metrics=metrics, service="worker-entry", supersedes=supersedes,
                        version=old.version + 1 if old else 1)
    db.add(evidence)
    if old:
        old.superseded_by = evidence_id
    db.flush()
    if (mime.startswith("image/") and quality == "good") or (mime == "application/pdf" and quality != "unreadable"):
        if vision.can_read(pack, step_id):  # read by process_evidence, so the upload itself stays quick
            evidence.status = "processing"
            evidence.provider_status = "pending"
            evidence.service = "vision-ocr"
        else:
            ocr = processing.local_ocr(content) if mime.startswith("image/") else ""
            evidence.notes = f"OCR: {ocr[:2000]}" if ocr else "OCR unavailable; manual confirmation required"
            extracted = processing.extract_fields(ocr, pack, step_id) if ocr else []
            evidence.extracted = extracted
            evidence.service = "vision-ocr" if ocr else "worker-entry"
            for value in extracted:
                spec = field_by_id(pack, value["fieldId"])
                add_candidate(db, task, spec.id, evidence, value["value"], value.get("unit"),
                          value.get("confidence"), spec.sourceKind, value.get("matchedText"), "local-ocr",
                          tolerance=spec.conflictTolerance)
    audit(db, task, user, "Evidence captured", {"evidenceId": evidence_id, "sha256": digest,
                                                 "quality": quality, "supersedes": supersedes})
    finish(db, task)
    db.expire_all()
    return task_view(db, get_task(db, task_id, user))


# Readings not yet saved, and those under way, so asking again never pays for the same photo twice.
_readings: dict[str, dict] = {}
_reading_now: set[str] = set()


@app.post("/api/v1/tasks/{task_id}/evidence/{evidence_id}/process")
def process_evidence(task_id: str, evidence_id: str, idempotency_key: str | None = Header(default=None),
                     if_match: str | None = Header(default=None), db: Session = Depends(get_db),
                     user: Profile = Depends(require_role("worker"))):
    def waiting(task):
        evidence = next((e for e in task.evidence if e.id == evidence_id), None)
        if not evidence:
            raise HTTPException(404, "Evidence not found")
        return evidence if evidence.status == "processing" and not evidence.superseded_by else None

    task = get_task(db, task_id, user)
    evidence = waiting(task)
    if not evidence or evidence_id in _reading_now:
        return task_view(db, task)
    pack = pack_for(db, task)
    reading = _readings.get(evidence_id)
    if not reading:
        _reading_now.add(evidence_id)
        try:
            object_key, mime, step_id = evidence.object_key, evidence.mime, evidence.step_id
            db.rollback()  # reading takes seconds: hold no lock or database connection meanwhile
            try:
                content = storage.get(object_key)
            except Exception:
                raise HTTPException(502, "The saved file could not be opened; retry later") from None
            values = vision.read(content, mime, pack, step_id)
            if values is None and mime.startswith("image/"):
                ocr = processing.extract_fields(processing.local_ocr(content), pack, step_id)
            else:
                ocr = []
            if len(_readings) > 100:
                _readings.clear()
            reading = _readings[evidence_id] = {"values": values, "ocr": ocr}
        finally:
            _reading_now.discard(evidence_id)
    db.expire_all()
    task = get_task(db, task_id, user, write=True)
    evidence = waiting(task)
    if not evidence:
        return task_view(db, task)
    key, version = _headers(idempotency_key, if_match)
    status = "failed" if reading["values"] is None else "completed"
    if not mutation(db, task, user, key, version, {"evidenceId": evidence_id, "providerStatus": status}):
        return task_view(db, task)
    evidence.provider_status = status
    evidence.status = "ready"
    if status == "completed":
        extracted = [{"fieldId": field_id, "value": found["value"], "unit": field_by_id(pack, field_id).unit,
                      "confidence": None, "matchedText": found["seen"], "rule": "ai-vision"}
                     for field_id, found in reading["values"].items()]
        evidence.notes = "Read by AI; each value requires human confirmation"
    else:
        extracted = reading["ocr"]
        evidence.notes = "Photo reading unavailable; " + ("local OCR used" if extracted else "manual review required")
    evidence.extracted = extracted
    for value in extracted:
        spec = field_by_id(pack, value["fieldId"])
        add_candidate(db, task, spec.id, evidence, value["value"], value.get("unit"), None, spec.sourceKind,
                      value.get("matchedText"), "ai-vision" if status == "completed" else "local-ocr",
                      tolerance=spec.conflictTolerance)
    audit(db, task, "vision-ocr", "Vision processing completed", {"evidenceId": evidence.id,
                                                                   "providerStatus": status})
    finish(db, task)
    _readings.pop(evidence_id, None)
    db.expire_all()
    return task_view(db, get_task(db, task_id, user))


@app.get("/api/v1/tasks/{task_id}/evidence/{evidence_id}/file")
def evidence_file(task_id: str, evidence_id: str, db: Session = Depends(get_db), user: Profile = Depends(current_user)):
    task = get_task(db, task_id, user)
    evidence = next((e for e in task.evidence if e.id == evidence_id), None)
    if not evidence or not evidence.object_key:
        raise HTTPException(404, "Evidence not found")
    return Response(storage.get(evidence.object_key), media_type=evidence.mime,
                    headers={"Content-Disposition": "attachment"})


@app.post("/api/v1/tasks/{task_id}/turns")
def turn(task_id: str, body: TurnIn, idempotency_key: str | None = Header(default=None),
         if_match: str | None = Header(default=None), db: Session = Depends(get_db),
         user: Profile = Depends(require_role("worker"))):
    task = get_task(db, task_id, user, write=True)
    pack = pack_for(db, task)
    key, version = _headers(idempotency_key, if_match)
    if not mutation(db, task, user, key, version, body.model_dump()):
        return task_view(db, task)
    evidence = next((e for e in task.evidence if e.id == body.evidenceId), None) if body.evidenceId else None
    if body.evidenceId and (not evidence or evidence.status != "ready" or evidence.superseded_by or
                            evidence.step_id != task.current_step_id or evidence.type != "audio"):
        raise HTTPException(422, "Audio evidence must belong to the current step and be ready")
    if evidence and evidence.quality == "unreadable":
        raise HTTPException(422, "Recording quality failed; please retake it")
    text = (body.text or "").strip()
    if evidence and evidence.type == "audio" and not text:
        try:
            text, service = processing.transcribe(storage.get(evidence.object_key), evidence.mime or "audio/webm", body.lang)
        except Exception:
            raise HTTPException(502, "Speech transcription failed; recording was retained") from None
        if service == "unavailable":
            raise HTTPException(503, "Speech provider unavailable; recording was retained")
        evidence.service = service
    if not text:
        raise HTTPException(422, "No intelligible words; please retry or type a note")
    if not evidence:
        evidence = Evidence(id=uid("E"), task_id=task.id, step_id=task.current_step_id, type="note",
                            label="Typed worker note", status="ready", quality="unchecked", service="worker-entry",
                            transcript=text)
        db.add(evidence)
        db.flush()
    evidence.transcript = text
    evidence.transcript_lang = body.lang
    worker_message = Message(id=uid("M"), task_id=task.id, role="worker", text=text, lang=body.lang,
                             step_id=task.current_step_id, evidence_id=evidence.id, kind="transcript")
    db.add(worker_message)
    extracted = processing.extract_fields(text, pack, task.current_step_id)
    evidence.extracted = extracted
    for value in extracted:
        spec = field_by_id(pack, value["fieldId"])
        add_candidate(db, task, spec.id, evidence, value["value"], value.get("unit"),
                      value.get("confidence"), spec.sourceKind, value.get("matchedText"), "label-extractor",
                      tolerance=spec.conflictTolerance)
    if authority_request(text, pack):
        db.add(Escalation(id=uid("ESC"), task_id=task.id, reason="Out-of-authority request",
                          worker_request=text, related_evidence_ids=[evidence.id]))
        task.step_status = {**task.step_status, task.current_step_id: "escalated"}
        audit(db, task, user, "Authority boundary hit", {"evidenceId": evidence.id})
        kind = "escalation"
    else:
        task.step_status = {**task.step_status, task.current_step_id: "needs-confirmation" if extracted else "evidence-required"}
        audit(db, task, user, "Worker turn", {"evidenceId": evidence.id, "extractedFields": [x["fieldId"] for x in extracted]})
        kind = "confirmation" if extracted else "prompt"
    step = next((s for s in pack.steps if s.id == task.current_step_id), None)
    labels = {f.id: f.label for f in pack.fields}
    missing = [f.label for f in pack.fields if f.stepId == task.current_step_id and f.sourceKind != "calculated"
               and f.id not in {x["fieldId"] for x in extracted}]
    hindi = body.lang.startswith("hi")
    reply, reply_service = voice.compose(
        name=body.character, lang=body.lang, kind=kind, worker_text=text,
        step_title=((hindi and step.titleHi) or step.title) if step else task.title,
        step_instruction=((hindi and step.instructionHi) or step.instruction) if step else "",
        extracted=[{**x, "label": labels.get(x["fieldId"], x["fieldId"])} for x in extracted], missing=missing)
    db.add(Message(id=uid("M"), task_id=task.id, role="copilot", text=reply, lang=body.lang,
                   step_id=task.current_step_id, evidence_id=evidence.id, kind=kind,
                   meta={"extracted": extracted, "service": evidence.service,
                         "character": voice.character(body.character), "replyService": reply_service}))
    finish(db, task)
    db.expire_all()
    return task_view(db, get_task(db, task_id, user))


@app.post("/api/v1/tasks/{task_id}/fields")
def propose_field(task_id: str, body: CandidateIn, idempotency_key: str | None = Header(default=None),
                  if_match: str | None = Header(default=None), db: Session = Depends(get_db),
                  user: Profile = Depends(require_role("worker"))):
    task = get_task(db, task_id, user, write=True)
    pack = pack_for(db, task)
    spec = next((f for f in pack.fields if f.id == body.fieldId), None)
    evidence = next((e for e in task.evidence if e.id == body.evidenceId and e.status == "ready"), None)
    if not spec or not evidence or spec.sourceKind == "calculated" or evidence.superseded_by or evidence.step_id != spec.stepId:
        raise HTTPException(422, "Field and current evidence are required")
    if spec.type == "boolean" and type(body.value) is not bool:
        raise HTTPException(422, "Choose yes or no for this field")
    key, version = _headers(idempotency_key, if_match)
    if not mutation(db, task, user, key, version, body.model_dump()):
        return task_view(db, task)
    add_candidate(db, task, spec.id, evidence, body.value, body.unit or spec.unit, None, spec.sourceKind,
                  extractor="worker-entry", tolerance=spec.conflictTolerance)
    audit(db, task, user, "Field proposed", {"fieldId": spec.id, "evidenceId": evidence.id})
    finish(db, task)
    db.expire_all()
    return task_view(db, get_task(db, task_id, user))


@app.get("/api/v1/tasks/{task_id}/fields/{field_id}/candidates")
def field_candidates(task_id: str, field_id: str, db: Session = Depends(get_db),
                     user: Profile = Depends(current_user)):
    task = get_task(db, task_id, user)
    if field_id not in {f.id for f in pack_for(db, task).fields}:
        raise HTTPException(404, "Field not found")
    return [{"id": c.id, "fieldId": c.field_id, "evidenceId": c.evidence_id, "value": c.value,
             "unit": c.unit, "confidence": c.confidence, "status": c.status,
             "matchedText": c.matched_text, "extractor": c.extractor}
            for c in sorted(task.candidates, key=lambda c: c.created_at) if c.field_id == field_id]


@app.post("/api/v1/tasks/{task_id}/fields/{field_id}/confirm")
def confirm_field(task_id: str, field_id: str, body: CandidateChoice,
                  idempotency_key: str | None = Header(default=None), if_match: str | None = Header(default=None),
                  db: Session = Depends(get_db), user: Profile = Depends(require_role("worker"))):
    task = get_task(db, task_id, user, write=True)
    candidate = next((c for c in task.candidates if c.id == body.candidateId and c.field_id == field_id), None)
    if not candidate or not any(e.id == candidate.evidence_id and e.status == "ready" and e.quality not in ("blurred", "dark", "glare", "unreadable") and not e.superseded_by for e in task.evidence):
        raise HTTPException(422, "Candidate needs usable, current evidence")
    if any(c.field_id == field_id and not c.resolved_candidate_id for c in task.conflicts):
        raise HTTPException(409, "Resolve the conflicting sources first")
    key, version = _headers(idempotency_key, if_match)
    if not mutation(db, task, user, key, version, body.model_dump()):
        return task_view(db, task)
    for other in task.candidates:
        if other.field_id == field_id and other.status == "confirmed":
            other.status = "superseded"
    candidate.status = "confirmed"
    candidate.confirmed_by = user.user_id
    candidate.confirmed_at = utcnow()
    audit(db, task, user, "Field confirmed", {"candidateId": candidate.id, "evidenceId": candidate.evidence_id})
    finish(db, task)
    db.expire_all()
    return task_view(db, get_task(db, task_id, user))


@app.post("/api/v1/tasks/{task_id}/conflicts/{conflict_id}/resolve")
def resolve_conflict(task_id: str, conflict_id: str, body: CandidateChoice,
                     idempotency_key: str | None = Header(default=None), if_match: str | None = Header(default=None),
                     db: Session = Depends(get_db), user: Profile = Depends(require_role("worker", "reviewer"))):
    task = get_task(db, task_id, user, write=True)
    conflict = next((c for c in task.conflicts if c.id == conflict_id), None)
    if not conflict or body.candidateId not in conflict.candidate_ids:
        raise HTTPException(422, "Choose a candidate from this conflict")
    key, version = _headers(idempotency_key, if_match)
    if not mutation(db, task, user, key, version, body.model_dump()):
        return task_view(db, task)
    chosen = next(c for c in task.candidates if c.id == body.candidateId)
    if not any(e.id == chosen.evidence_id and e.status == "ready" and not e.superseded_by and
               e.quality not in ("blurred", "dark", "glare", "unreadable") for e in task.evidence):
        raise HTTPException(422, "Chosen candidate no longer has usable evidence")
    conflict.resolved_candidate_id = chosen.id
    conflict.resolved_by = user.user_id
    conflict.resolved_at = utcnow()
    for other in task.candidates:
        if other.field_id == conflict.field_id and other.status == "confirmed":
            other.status = "superseded"
    chosen.status = "confirmed"
    chosen.confirmed_by = user.user_id
    chosen.confirmed_at = utcnow()
    audit(db, task, user, "Contradiction resolved", {"conflictId": conflict.id,
                                                     "candidateId": chosen.id, "evidenceId": chosen.evidence_id})
    finish(db, task)
    db.expire_all()
    return task_view(db, get_task(db, task_id, user))


@app.post("/api/v1/tasks/{task_id}/steps/{step_id}/complete")
def complete_step(task_id: str, step_id: str, idempotency_key: str | None = Header(default=None),
                  if_match: str | None = Header(default=None), db: Session = Depends(get_db),
                  user: Profile = Depends(require_role("worker"))):
    task = get_task(db, task_id, user, write=True)
    pack = pack_for(db, task)
    step = next((s for s in pack.steps if s.id == step_id), None)
    if not step:
        raise HTTPException(404, "Step not found")
    if any(task.step_status.get(dep) != "completed" for dep in step.dependsOn):
        raise HTTPException(409, "Complete prerequisite steps first")
    failures = [r for r in evaluate(task, pack) if r["result"] == "fail" and r.get("stepId") == step_id]
    if failures:
        raise HTTPException(409, {"code": "step_blocked", "rules": failures})
    key, version = _headers(idempotency_key, if_match)
    if not mutation(db, task, user, key, version, {"stepId": step_id}):
        return task_view(db, task)
    task.step_status = {**task.step_status, step_id: "completed"}
    steps = sorted(pack.steps, key=lambda s: s.order)
    index = steps.index(step)
    if not correction_request(task, pack) and index + 1 < len(steps):
        task.current_step_id = steps[index + 1].id
    if task.state == "Assigned":
        task.state = "In Progress"
    audit(db, task, user, "Checklist step completed", {"stepId": step_id})
    finish(db, task)
    db.expire_all()
    return task_view(db, get_task(db, task_id, user))


@app.post("/api/v1/tasks/{task_id}/escalations")
def create_escalation(task_id: str, body: EscalationIn, idempotency_key: str | None = Header(default=None),
                      if_match: str | None = Header(default=None), db: Session = Depends(get_db),
                      user: Profile = Depends(require_role("worker"))):
    task = get_task(db, task_id, user, write=True)
    key, version = _headers(idempotency_key, if_match)
    if not mutation(db, task, user, key, version, body.model_dump()):
        return task_view(db, task)
    db.add(Escalation(id=uid("ESC"), task_id=task.id, reason=body.reason, worker_request=body.request,
                      required_qualification=body.qualification,
                      related_evidence_ids=[e.id for e in task.evidence if not e.superseded_by]))
    audit(db, task, user, "Escalation raised", {"request": body.request})
    finish(db, task)
    db.expire_all()
    return task_view(db, get_task(db, task_id, user))


@app.get("/api/v1/tasks/{task_id}/validation")
def validation(task_id: str, db: Session = Depends(get_db), user: Profile = Depends(current_user)):
    task = get_task(db, task_id, user)
    pack = pack_for(db, task)
    return {"taskVersion": task.version, "readyForReview": ready_for_review(task, pack),
            "outcomes": evaluate(task, pack)}


def store_pdf(key: str, content: dict, status: str) -> None:
    """Runs after the reply, so nobody waits for it. It leaves the saved report alone: the database locks those."""
    from .pdf import render_dossier
    try:
        storage.put(key, render_dossier(content, status), "application/pdf")
    except Exception as error:
        logging.getLogger("uvicorn.error").warning("Report PDF was not stored (%s)", type(error).__name__)


@app.post("/api/v1/tasks/{task_id}/submit")
def submit(task_id: str, background: BackgroundTasks, idempotency_key: str | None = Header(default=None), if_match: str | None = Header(default=None),
           db: Session = Depends(get_db), user: Profile = Depends(require_role("worker"))):
    if already_applied(db, task := get_task(db, task_id, user), user, idempotency_key, {"submit": True}):
        return task_view(db, task)
    task = get_task(db, task_id, user, write=True)
    pack = pack_for(db, task)
    if not ready_for_review(task, pack):
        raise HTTPException(409, {"code": "not_ready", "rules": evaluate(task, pack)})
    key, version = _headers(idempotency_key, if_match)
    if not mutation(db, task, user, key, version, {"submit": True}):
        return task_view(db, task)
    task.state = "Expert Review"
    task.version += 1
    audit(db, task, user, "Submitted to manager" if db.get(Profile, task.reviewer_id).role == "admin" else "Submitted for expert review", {"taskVersion": task.version})
    db.flush()
    db.expire(task, ["audit"])
    content = dossier_content(db, task)
    dossier = Dossier(id=uid("D"), task_id=task.id, task_version=task.version,
                      status="Under Review", content=content)
    dossier.pdf_object_key = f"{task.id}/dossiers/{dossier.id}.pdf"
    db.add(dossier)
    finish(db, task, increment=False)
    background.add_task(store_pdf, dossier.pdf_object_key, content, dossier.status)
    db.expire_all()
    return task_view(db, get_task(db, task_id, user))


@app.post("/api/v1/tasks/{task_id}/review")
def review(task_id: str, body: ReviewIn, background: BackgroundTasks, idempotency_key: str | None = Header(default=None),
           if_match: str | None = Header(default=None), db: Session = Depends(get_db),
           user: Profile = Depends(require_role("admin", "reviewer"))):
    body.remarks = body.remarks.strip()
    body.conclusion = (body.conclusion or "").strip() or None
    if body.decision == "return":
        body.conclusion = None
    if already_applied(db, task := get_task(db, task_id, user), user, idempotency_key, body.model_dump()):
        return task_view(db, task)
    task = get_task(db, task_id, user, write=True)
    manager = user.role == "admin"
    if manager and task.reviewer_id != user.user_id:
        raise HTTPException(403, "Only the assigning manager can decide this submission")
    if task.state != "Expert Review":
        raise HTTPException(409, "This report already has a decision. Refresh to see the latest version.")
    detail = {"decision": body.decision, "qualification": user.qualification}
    if body.decision == "return":
        pack = pack_for(db, task)
        step_id = body.stepId or task.current_step_id
        if not body.remarks or not any(s.id == step_id for s in pack.steps):
            raise HTTPException(422, "Choose a valid step and explain the correction")
        detail.update(stepId=step_id, baseline=step_digest(task, pack, step_id))
    if manager and body.decision == "sign_off":
        if body.conclusion:
            raise HTTPException(422, "Manager approval cannot include a professional conclusion")
        if not body.remarks:
            raise HTTPException(422, "Add feedback for the worker")
        detail["scope"] = "record completeness only"
    elif body.decision == "sign_off" and (not body.conclusion or not user.qualification):
        raise HTTPException(422, "Sign-off requires a conclusion and a registered qualification")
    key, version = _headers(idempotency_key, if_match)
    if not mutation(db, task, user, key, version, body.model_dump()):
        return task_view(db, task)
    if body.decision == "return":
        task.current_step_id = step_id
        task.step_status = {**task.step_status, step_id: "in-progress"}
    db.add(Review(id=uid("R"), task_id=task.id, reviewer_id=user.user_id,
                  decision=body.decision, conclusion=body.conclusion, remarks=body.remarks))
    task.state = "Reviewed" if body.decision == "sign_off" else "In Progress"
    task.version += 1
    # Administrative acceptance does not resolve professional questions.
    for e in task.escalations:
        if not manager and e.status in ("open", "under-review"):
            e.status = "answered" if body.decision == "sign_off" else "returned"
            e.reviewer_remarks = body.remarks
            e.reviewed_by = user.user_id
            e.reviewed_at = utcnow()
    approval = "Manager approved task record" if manager else "Professional conclusion recorded"
    audit(db, task, user, approval if body.decision == "sign_off" else "Task returned",
          detail)
    db.flush()
    db.expire(task, ["reviews", "audit"])
    content = dossier_content(db, task)
    dossier = Dossier(id=uid("D"), task_id=task.id, task_version=task.version,
                      status="Reviewed" if body.decision == "sign_off" else "Incomplete", content=content)
    dossier.pdf_object_key = f"{task.id}/dossiers/{dossier.id}.pdf"
    db.add(dossier)
    finish(db, task, increment=False)
    background.add_task(store_pdf, dossier.pdf_object_key, content, dossier.status)
    db.expire_all()
    return task_view(db, get_task(db, task_id, user))


def _dossier(db: Session, task: Task) -> Dossier:
    dossier = db.scalar(select(Dossier).where(Dossier.task_id == task.id).order_by(Dossier.task_version.desc()))
    if not dossier:
        raise HTTPException(404, "Submit the task to create a dossier")
    return dossier


@app.get("/api/v1/tasks/{task_id}/dossier.json")
def dossier_json(task_id: str, db: Session = Depends(get_db), user: Profile = Depends(current_user)):
    return _dossier(db, get_task(db, task_id, user)).content


@app.get("/api/v1/tasks/{task_id}/dossier.pdf")
def dossier_pdf(task_id: str, db: Session = Depends(get_db), user: Profile = Depends(current_user)):
    from .pdf import render_dossier

    dossier = _dossier(db, get_task(db, task_id, user))
    try:
        pdf = storage.get(dossier.pdf_object_key)
    except Exception:  # not stored yet, or storage is unavailable: draw it from the same saved report
        pdf = render_dossier(dossier.content, dossier.status)
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{task_id}-dossier.pdf"'})


@app.get("/api/v1/tasks/{task_id}/audit/verify")
def verify_audit(task_id: str, db: Session = Depends(get_db), user: Profile = Depends(current_user)):
    task = get_task(db, task_id, user)
    previous = "0" * 64
    for event in sorted(task.audit, key=lambda a: a.sequence):
        canonical = json.dumps({"taskId": task.id, "sequence": event.sequence, "actor": event.actor_id,
                                "role": event.role, "action": event.action, "detail": event.detail,
                                "at": iso(event.created_at)}, sort_keys=True, separators=(",", ":"))
        expected = hashlib.sha256((previous + canonical).encode()).hexdigest()
        if event.prev_hash != previous or event.hash != expected:
            return {"valid": False, "brokenAt": event.sequence}
        previous = event.hash
    return {"valid": True, "events": len(task.audit), "head": previous}
