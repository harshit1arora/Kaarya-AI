from __future__ import annotations

import io
import json
import os
import re
import subprocess

import cv2
import httpx
import numpy as np
from PIL import Image

from .schemas import TaskPackSpec


def image_quality(content: bytes) -> dict:
    image = Image.open(io.BytesIO(content)).convert("L")
    image.thumbnail((1200, 1200))
    gray = np.asarray(image)
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    luminance = float(gray.mean())
    contrast = float(gray.std())
    verdict = "blurred" if sharpness < 45 else "dark" if luminance < 45 else "glare" if luminance > 240 else "good"
    return {"sharpness": round(sharpness, 2), "luminance": round(luminance, 2),
            "contrast": round(contrast, 2), "verdict": verdict,
            "reason": "Measured server-side image quality"}


def audio_quality(content: bytes) -> dict:
    try:
        decoded = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", "pipe:0", "-ac", "1", "-ar", "16000", "-f", "s16le", "pipe:1"],
            input=content, capture_output=True, timeout=12, check=True,
        ).stdout
        samples = np.frombuffer(decoded, dtype=np.int16).astype(np.float32)
        duration = len(samples) / 16000
        rms = float(np.sqrt(np.mean(samples ** 2))) if len(samples) else 0.0
        verdict = "unreadable" if duration < 0.5 or duration > 30 or rms < 80 else "good"
        return {"durationSeconds": round(duration, 2), "signalRms": round(rms, 2),
                "verdict": verdict, "reason": "Audio duration and signal-level precheck; transcript still requires confirmation"}
    except FileNotFoundError:
        return {"verdict": "unchecked", "reason": "ffmpeg unavailable on this development machine"}
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return {"verdict": "unreadable", "reason": "Audio could not be decoded"}


def local_ocr(content: bytes) -> str:
    try:
        import pytesseract
        image = Image.open(io.BytesIO(content))
        return pytesseract.image_to_string(image, config="--psm 11").strip()
    except (ImportError, OSError, RuntimeError):
        return ""


def vision_submit(content: bytes, mime: str, pack: TaskPackSpec, step_id: str, evidence_id: str) -> str | None:
    key = os.getenv("SARVAM_API_KEY")
    fields = [f for f in pack.fields if f.stepId == step_id and f.sourceKind != "calculated"]
    if not key or not fields:
        return None
    schema = {"type": "object", "properties": {
        f.id: {"type": "number" if f.type == "number" else "boolean" if f.type == "boolean" else "string",
               "description": f"{f.label}. {f.help or ''} {('Unit: ' + f.unit) if f.unit else ''}"}
        for f in fields}}
    with httpx.Client(timeout=45) as client:
        response = client.post(
            "https://api.sarvam.ai/doc-ai/v1/job/extract",
            headers={"api-subscription-key": key, "Idempotency-Key": evidence_id},
            files={"file": ("evidence.png" if mime.startswith("image/") else "evidence.pdf", content, mime)},
            data={"schema": json.dumps(schema), "language": "indic", "output_format": "json", "mode": "basic"},
        )
        response.raise_for_status()
        return response.json()["job_id"]


def vision_poll(job_id: str) -> tuple[str, dict | None]:
    key = os.environ["SARVAM_API_KEY"]
    with httpx.Client(timeout=30) as client:
        response = client.get(f"https://api.sarvam.ai/doc-ai/v1/job/{job_id}/status",
                              headers={"api-subscription-key": key})
        response.raise_for_status()
        status = response.json()["status"]
        if status not in ("completed", "partially_completed"):
            return status, None
        result = client.get(f"https://api.sarvam.ai/doc-ai/v1/job/{job_id}/results",
                            headers={"api-subscription-key": key})
        result.raise_for_status()
        return status, result.json()


def transcribe(content: bytes, mime: str, lang: str) -> tuple[str, str]:
    key = os.getenv("SARVAM_API_KEY")
    if not key:
        return "", "unavailable"
    with httpx.Client(timeout=45) as client:
        response = client.post(
            "https://api.sarvam.ai/speech-to-text",
            headers={"api-subscription-key": key},
            files={"file": ("recording.webm", content, mime)},
            data={"model": "saaras:v4", "mode": "codemix", "language_code": lang},
        )
        response.raise_for_status()
        return str(response.json().get("transcript") or ""), "sarvam-stt"


_UNITS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
          "eight": 8, "nine": 9}
_TEENS = {"ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
          "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
         "eighty": 80, "ninety": 90}
_SCALES = {"thousand": 1_000, "lakh": 100_000, "lac": 100_000, "million": 1_000_000, "crore": 10_000_000}
# Indian ("1,23,456") and western ("123,456") digit grouping.
_DIGITS = r"\d+(?:,\d{2,3})*(?:\.\d+)?"
_NUMBER_WORD = "|".join([*_UNITS, *_TEENS, *_TENS, *_SCALES, "hundred", "point", "and", "oh", "double", "triple"])
_NUMBER_TOKEN = re.compile(rf"(?:[ \t]+|(?<=[a-z])-)?({_DIGITS}|(?:{_NUMBER_WORD})\b)", re.IGNORECASE)


def _number_phrase(text: str) -> list[str]:
    """The run of number tokens at the start of text, broken by any other word or punctuation."""
    tokens, position = [], 0
    while match := _NUMBER_TOKEN.match(text, position):
        tokens.append(match.group(1).lower())
        position = match.end()
    while tokens and tokens[-1] in ("and", "point"):
        tokens.pop()
    return tokens


def _whole(tokens: list[str]) -> float | None:
    if len(tokens) > 1 and all(t in _UNITS or t == "oh" for t in tokens):
        return float("".join(str(_UNITS.get(t, 0)) for t in tokens))  # read out digit by digit
    total, current, last = 0.0, 0.0, None
    for token in tokens:
        if token == "and" and last in ("hundred", "scale"):
            continue
        if token == "hundred":
            if last == "hundred" or current >= 100:
                return None
            current, last = (current or 1) * 100, "hundred"
        elif token in _SCALES:
            if last == "scale" or current >= 1000:
                return None
            total, current, last = total + (current or 1) * _SCALES[token], 0.0, "scale"
        elif token in _UNITS:
            if last not in (None, "tens", "hundred", "scale"):
                return None
            current, last = current + _UNITS[token], "unit"
        elif token in _TEENS or token in _TENS:
            if last not in (None, "hundred", "scale"):
                return None
            current, last = current + _TEENS.get(token, _TENS.get(token, 0)), "tens" if token in _TENS else "unit"
        elif token[0].isdigit():
            if last not in (None, "hundred", "scale"):
                return None
            current, last = current + float(token.replace(",", "")), "digits"
        else:
            return None
    return total + current if last else None


def _number(tokens: list[str]) -> float | None:
    """Read a whole spoken or typed number. Anything ambiguous is None, never a partial value."""
    if "point" not in tokens:
        return _whole(tokens)
    split = tokens.index("point")
    whole, decimals = _whole(tokens[:split]), tokens[split + 1:]
    if whole is None or whole != int(whole) or not decimals:
        return None
    if not all(t in _UNITS or t == "oh" or t.isdigit() for t in decimals):
        return None
    return float(f"{int(whole)}." + "".join(t if t.isdigit() else str(_UNITS.get(t, 0)) for t in decimals))


def extract_fields(text: str, pack: TaskPackSpec, step_id: str) -> list[dict]:
    if re.search(r"\b(?:might|maybe|perhaps|approximately|around)\b|शायद|लगभग", text, re.IGNORECASE):
        return []
    found = []
    for field in pack.fields:
        if field.stepId != step_id or field.sourceKind == "calculated":
            continue
        # Longest first, so "serial number" wins over a shorter label it overlaps.
        labels = sorted([field.label, field.id.replace("_", " "), *field.aliases], key=len, reverse=True)
        if field.type == "number":
            for label in labels:
                pattern = re.escape(label).replace(r"\ ", r"\s+") + r"\s*(?:is\b|=|:|at\b|was\b|है)?\s*(-)?"
                match = re.search(pattern, text, re.IGNORECASE)
                if not match:
                    continue
                tokens = _number_phrase(text[match.end():])
                value = _number(tokens) if tokens else None
                if value is not None:
                    found.append({"fieldId": field.id, "value": -value if match.group(1) else value,
                                  "unit": field.unit, "confidence": None, "rule": "label-number",
                                  "matchedText": f"{match.group(0)}{' '.join(tokens)}".strip()})
                    break
        elif field.type in ("text", "enum"):
            for label in labels:
                # "meter serial number is M42": "number" belongs to the label, not the value.
                pattern = (re.escape(label).replace(r"\ ", r"\s+") +
                           r"(?:\s+(?:number\b|no\b\.?|id\b))?\s*(?:is\b|=|:|है)?\s*([^,.;\n]+)")
                match = re.search(pattern, text, re.IGNORECASE)
                value = re.sub(r"\s+(?:है|hai)$", "", match.group(1).strip()) if match else ""
                if value:
                    found.append({"fieldId": field.id, "value": value, "unit": field.unit,
                                  "confidence": None, "matchedText": match.group(0), "rule": "label-text"})
                    break
    return found
