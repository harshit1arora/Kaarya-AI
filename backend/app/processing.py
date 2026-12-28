from __future__ import annotations

import io
import json
import os
import re
import unicodedata
import subprocess

import cv2
import httpx
import numpy as np
from PIL import Image
from pypdf import PdfReader

from .schemas import TaskPackSpec


def image_quality(content: bytes) -> dict:
    image = Image.open(io.BytesIO(content))
    image.draft("L", (1200, 1200))  # large phone photos decode at a reduced size
    image = image.convert("L")
    image.thumbnail((1200, 1200))
    gray = np.asarray(image)
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    luminance = float(gray.mean())
    contrast = float(gray.std())
    verdict = "blurred" if sharpness < 45 else "dark" if luminance < 45 else "glare" if luminance > 240 else "good"
    return {"sharpness": round(sharpness, 2), "luminance": round(luminance, 2),
            "contrast": round(contrast, 2), "verdict": verdict,
            "reason": "Measured server-side image quality"}


def pdf_opens(content: bytes) -> bool:
    try:
        return len(PdfReader(io.BytesIO(content)).pages) > 0
    except Exception:  # damaged, cut off, or locked with a password
        return False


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
               "description": f"{f.label}. {f.help or ''} {('Unit: ' + f.unit) if f.unit else ''}"
                              f"{(' One of: ' + ', '.join(f.enumOptions)) if f.enumOptions else ''}"}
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


def vision_value(field, value):
    """A value read from a photo in the form the checklist accepts, or None when it is unusable."""
    if isinstance(value, str):
        value = value.strip()
    if value is None or value == "":
        return None
    if field.type == "enum":
        return next((o for o in field.enumOptions or [] if o.casefold() == str(value).casefold()), None)
    return value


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
# Hindi numbers 0-99 are irregular, so each is listed. Index is the value.
_HINDI = ("शून्य एक दो तीन चार पाँच छह सात आठ नौ दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह उन्नीस "
          "बीस इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस तीस इकतीस बत्तीस तैंतीस चौंतीस पैंतीस "
          "छत्तीस सैंतीस अड़तीस उनतालीस चालीस इकतालीस बयालीस तैंतालीस चवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस "
          "उनचास पचास इक्यावन बावन तिरपन चौवन पचपन छप्पन सत्तावन अट्ठावन उनसठ साठ इकसठ बासठ तिरसठ चौंसठ पैंसठ "
          "छियासठ सड़सठ अड़सठ उनहत्तर सत्तर इकहत्तर बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर "
          "उन्यासी अस्सी इक्यासी बयासी तिरासी चौरासी पचासी छियासी सत्तासी अट्ठासी नवासी नब्बे इक्यानवे बानवे "
          "तिरानवे चौरानवे पचानवे छियानवे सत्तानवे अट्ठानवे निन्यानवे").split()


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


_ENGLISH_UNIT = {value: word for word, value in _UNITS.items()}
_HINDI_TOKENS = {_nfc(word): _ENGLISH_UNIT.get(value, str(value)) for value, word in enumerate(_HINDI)}
_HINDI_TOKENS.update({_nfc(k): v for k, v in {
    "पांच": "five", "छः": "six", "पन्द्रह": "fifteen", "सौ": "hundred", "हज़ार": "thousand",
    "हजार": "thousand", "लाख": "lakh", "करोड़": "crore"}.items()})
# \b does not work after Devanagari vowel signs, so word ends are spelled out.
# The danda (U+0964, U+0965) is punctuation inside the Devanagari block, so it is left out.
_END = r"(?![\w\u0900-\u0963\u0966-\u097F])"
_NUMBER_WORD = "|".join(sorted([*_UNITS, *_TEENS, *_TENS, *_SCALES, *_HINDI_TOKENS,
                               "hundred", "point", "and", "oh", "double", "triple"], key=len, reverse=True))
# Speech-to-text writes some compounds as one word ("twentyone"), so a tens word may run into its unit.
_JOINED = rf"(?:{'|'.join(_TENS)})(?=(?:{'|'.join(list(_UNITS)[1:])}){_END})"
_NUMBER_TOKEN = re.compile(rf"(?:[ \t]+|(?<=[a-z])-)?({_DIGITS}|{_JOINED}|(?:{_NUMBER_WORD}){_END})", re.IGNORECASE)


def _number_phrase(text: str) -> tuple[list[str], int]:
    """The number tokens at the start of text and where they end. Empty if the phrase cannot be trusted."""
    tokens, position, hindi = [], 0, False
    while match := _NUMBER_TOKEN.match(text, position):
        word = match.group(1).lower()
        hindi = hindi or word in _HINDI_TOKENS
        tokens.append(_HINDI_TOKENS.get(word, word))
        position = match.end()
    while tokens and tokens[-1] in ("and", "point"):
        tokens.pop()
    # A number word with something glued on is still part of the number; dropping it would change the value.
    if tokens and re.match(rf"\s*(?:and\s+)?(?:{'|'.join(_TENS)}|hundred|thousand)\w+", text[position:], re.IGNORECASE):
        return [], position
    # An unrecognised Hindi word after a Hindi number may be more of it ("चार हज़ार ढाई सौ").
    if hindi and not re.match(rf"\s*(?:$|[.,;!?।]|(?:है|हैं|था|थी|और|लेकिन|यूनिट|kwh|units?){_END})",
                              text[position:], re.IGNORECASE):
        return [], position
    return tokens, position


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


_CORRECTION = re.compile(
    r"\b(?:sorry|i mean|correction|scratch that|no wait|wait no)\b|\bactually\s*,?\s*(?:it'?s\s+)?\w*\d|"
    r"\d[\w-]*\s*,?\s*\bno\b\s*,?\s*[A-Za-z-]*\d|"
    r"माफ़|माफ|गलती|नहीं नहीं|nahi nahi", re.IGNORECASE)
_ANOTHER_DAY = re.compile(r"\byesterday\b|\blast (?:week|month|year|time)\b", re.IGNORECASE)
_NEGATION = r"(?:\bnot\b|\bisn'?t\b|\bwasn'?t\b|\baren'?t\b|नहीं|\bnah(?:i|in|ee|een)\b)"
_QUESTION = re.compile(r"^\s*(?:what|which|where|why|how|can|could|is|are|does|did|should)\b|क्या|\?\s*$", re.IGNORECASE)
_EARLIER = re.compile(r"(?:\b(?:old|previous|last|earlier)\b|पिछली|पिछला|पुरानी|पुराना)\s+(?:[\w'’]+\s+){0,2}$", re.IGNORECASE)
_NOT_A_VALUE = re.compile(r"^(?:missing|unreadable|unknown|damaged|not)\b", re.IGNORECASE)
_CLAUSE_BREAK = re.compile(r"[,;]|\band\b|\bbut\b|\baur\b|\blekin\b|और|लेकिन", re.IGNORECASE)


def _number_at(sentence: str, start: int) -> tuple[float, int] | None:
    sign = re.compile(r"\s*(-)?").match(sentence, start)
    tokens, length = _number_phrase(sentence[sign.end():])
    value = _number(tokens) if tokens else None
    end = sign.end() + length
    if value is None or re.match(r"\s*(?:,|or\b|या)\s*\d", sentence[end:]):
        return None
    return (-value if sign.group(1) else value), end


def _text_at(sentence: str, start: int, pattern: str | None) -> tuple[str, int] | None:
    start = re.compile(r"\s*").match(sentence, start).end()
    if pattern:
        match = re.compile(pattern, re.IGNORECASE).match(sentence, start)
        # Whatever follows must end the value, or part of it would be dropped silently.
        follows = rf"\s*(?:$|[.,;!?।]|(?:and|but|है|hai|और|लेकिन|on|at|in|of|as|is){_END})"
        if not match or not re.match(follows, sentence[match.end():], re.IGNORECASE):
            return None
        return match.group(0), match.end()
    match = re.compile(r"[^,.;?!।\n]+").match(sentence, start)
    if not match:
        return None
    value = re.split(r"\s+(?:and|but|और|लेकिन)\s+(?=(?:the|it|i|there)\b)", match.group(0), flags=re.IGNORECASE)[0]
    value = re.sub(r"\s+(?:हैं|है|hain|hai)$", "", value.strip(), flags=re.IGNORECASE)
    if not value or _NOT_A_VALUE.match(value):
        return None
    return value, start + len(match.group(0))


def _field_matches(sentence: str, field, labels: list[str]):
    """Yield every value offered for one field in one sentence."""
    taken: list[tuple[int, int]] = []
    for label in labels:
        head = re.escape(label).replace(r"\ ", r"\s+").replace("number", r"(?:number\b|no\b\.?)")
        if field.type != "number":
            # "meter serial number is M42": "number" belongs to the label, not the value.
            head += rf"(?:\s+(?:number\b|no\b\.?|id\b|नंबर{_END}))?"
        head += rf"\s*(?:(?:is\b|are\b|at\b|was\b|were\b|=|:|है{_END}|हैं{_END})\s*)?"
        for match in re.finditer(head, sentence, re.IGNORECASE):
            if any(match.start() < end and start < match.end() for start, end in taken):
                continue
            taken.append(match.span())
            before = sentence[:match.start()]
            if _EARLIER.search(before):
                continue
            negated = re.match(rf"\s*(?:is\s+)?{_NEGATION}", sentence[match.end():], re.IGNORECASE)
            found = None if negated else (
                _number_at(sentence, match.end()) if field.type == "number"
                else _text_at(sentence, match.end(), field.pattern))
            if not found:
                continue
            value, end = found
            clause = _CLAUSE_BREAK.split(before)[-1] + sentence[match.start():end]
            after = rf"\s*(?:is\s+)?(?:{_NEGATION}|wrong\b|गलत)"
            if re.search(_NEGATION, clause, re.IGNORECASE) or re.match(after, sentence[end:], re.IGNORECASE):
                continue
            yield value, sentence[match.start():end].strip()


_BEGIN = r"(?<![\w\u0900-\u097F])"
# Words around a number that show it is not the count being asked for.
_NOT_THE_COUNT = re.compile(
    _BEGIN + r"(?:should|supposed|need(?:ed)?|want|out of|damaged|broken|torn|empty|missing|short|extra|"
    # Speech-to-text sometimes writes Hindi in Latin letters.
    r"chahiye|toot[aei]|tute|phat[aei]|kharab|khali|kam|zyada|pichh?l[aei]|puran[aei]|aadh[aei]|darjan|gayab|"
    r"half|dozens?|pairs?|आधा|आधे|आधी|दर्जन|"
    r"old|previous|last|earlier|चाहिए|चाहिये|टूटे|टूटा|टूटी|फटे|फटा|फटी|खराब|ख़राब|खाली|ख़ाली|कम|ज़्यादा|ज्यादा|"
    r"पिछली|पिछला|पिछले|पुरानी|पुराना|पुराने)" + _END, re.IGNORECASE)
_NAMES_A_THING = re.compile(
    _BEGIN + r"(?:step|number|no\.?|zone|room|floor|bay|rack|shelf|line|code|id|tag|page|part|नंबर|चरण|कमरा|मंज़िल|मंजिल)"
    r"\s*(?:is\s*)?$", re.IGNORECASE)
_OTHER_UNIT = re.compile(
    r"\s*(?:%|percent|st\b|nd\b|rd\b|th\b|minutes?\b|mins?\b|days?\b|weeks?\b|months?\b|years?\b|rupees?\b|rs\b|"
    r"o'?clock|am\b|pm\b|बजे|मिनट|दिन|रुपये|रुपए|प्रतिशत)", re.IGNORECASE)
_WRITTEN_SOURCE = re.compile(r"\b(?:list|register|slip|record|sheet|invoice|book)\b|रजिस्टर|सूची|पर्ची", re.IGNORECASE)
_FILLER = re.compile(_BEGIN + r"(?:it'?s|it is|there are|there is|i see|i can see|i counted|total|only|just|exactly|है|हैं|hai|hain|कुल|kul|sirf|mile|mila|mili|gine|dikh|rahe|raha|rahi|"
                     r"सिर्फ|सिर्फ़|केवल|मिले|मिला|मिली|गिने|दिख|रहे|रहा|रही)" + _END, re.IGNORECASE)
# How workers name common units in Hindi. Keys are the singular English word in the checklist.
_UNIT_NAMES = {"pack": ("packet", "पैक", "पैकेट"), "packet": ("pack", "पैक", "पैकेट"),
               "package": ("packet", "pack", "पैक", "पैकेट"),
               "box": ("carton", "dibba", "dibbe", "dabba", "dabbe", "peti", "डिब्बा", "डिब्बे", "डब्बा", "डब्बे", "बॉक्स", "पेटी", "पेटियाँ", "पेटियां"),
               "carton": ("box", "डिब्बा", "डिब्बे", "कार्टन"), "hour": ("ghanta", "ghante", "घंटा", "घंटे", "घण्टे"),
               "battery": ("बैटरी", "बैटरियाँ", "बैटरियां"), "cone": ("कोन",), "marker": ("मार्कर",),
               "piece": ("पीस", "नग"), "bag": ("बैग", "थैला", "थैले", "बोरी", "बोरियाँ"), "kwh": ("unit", "यूनिट"),
               "litre": ("liter", "लीटर"), "metre": ("meter", "मीटर"), "bottle": ("बोतल", "बोतलें"), "kit": ("किट",)}
_VAGUE = {"number", "count", "total", "received", "registered", "expected", "listed", "observed", "recorded",
          "visible", "sealed", "reading", "value", "included", "returned"}


def _singular(word: str) -> str:
    word = word.casefold()
    if word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith(("xes", "ches", "shes", "sses")):
        return word[:-2]
    return word[:-1] if word.endswith("s") and not word.endswith("ss") and len(word) > 3 else word


def _counted_things(field) -> set[str]:
    """What a number field counts: "boxes" for "Boxes received", with its everyday names."""
    words = {_singular(w) for w in re.findall(r"[^\W\d_]+", f"{field.unit or ''} {field.label}")} - _VAGUE
    words = {w for w in words if len(w) > 2}
    return words | {name for word in words for name in map(_nfc, _UNIT_NAMES.get(word, ()))}


def _only_number(sentences: list[str], field, step) -> tuple[float, str] | None:
    """The one number in an answer such as "24 boxes" or "Eighteen", which does not repeat the field's name."""
    found = []
    for sentence in sentences:
        position = 0
        while position < len(sentence):
            start = re.compile(_BEGIN + r"-?(?=\S)").search(sentence, position)
            if not start:
                break
            tokens, length = _number_phrase(sentence[start.start():].lstrip("-"))
            end = start.end() + length
            if not tokens and re.fullmatch(r"(?:\s*(?:and|point|oh))*", sentence[start.end():end], re.IGNORECASE):
                position = max(end, start.end() + 1)  # "and" alone is not a number
                continue
            found.append((_number_at(sentence, start.start()), sentence, start.start(), end))
            position = max(end, start.end() + 1)
    if len(found) != 1 or not found[0][0]:
        return None
    (value, end), sentence, start, _ = found[0]
    # "24-B" or "24/7" is a code, not a count.
    if re.match(r"[\w/-]", sentence[end:]) or _NAMES_A_THING.search(sentence[:start]) or _OTHER_UNIT.match(sentence[end:]):
        return None
    before, after = _CLAUSE_BREAK.split(sentence[:start])[-1], _CLAUSE_BREAK.split(sentence[end:])[0]
    clause = before + " " + after
    if _NOT_THE_COUNT.search(clause) or re.search(_NEGATION, clause, re.IGNORECASE):
        return None
    source = _WRITTEN_SOURCE.search(sentence)
    if source and not _WRITTEN_SOURCE.search(f"{step.title} {step.instruction} {field.label}"):
        return None
    said = {_singular(w) for w in re.findall(r"[\w\u0900-\u097F]+", clause)}
    if said & _counted_things(field) or not re.sub(r"[\W_]+", "", _FILLER.sub("", clause)):
        return value, sentence.strip()
    return None


def _choice(sentences: list[str], field, labels: list[str], alone: bool) -> tuple[str, str] | None:
    """The one allowed answer the worker named. Other wording never becomes a value."""
    options = sorted(field.enumOptions or [], key=len, reverse=True)
    if not options:
        return None
    pattern = re.compile(_BEGIN + "(" + "|".join(re.escape(_nfc(o)) for o in options) + ")" + _END, re.IGNORECASE)
    named = re.compile(_BEGIN + "(?:" + "|".join(re.escape(x).replace(r"\ ", r"\s+") for x in labels) + ")" + _END, re.IGNORECASE)
    found = {}
    for sentence in sentences:
        for clause in _CLAUSE_BREAK.split(sentence):
            # With several fields in a step, the worker has to say which one this answers.
            if not alone and not named.search(clause):
                continue
            for match in pattern.finditer(clause):
                rest = clause[:match.start()] + " " + clause[match.end():]
                if re.search(_NEGATION, rest, re.IGNORECASE):
                    return None
                option = next(o for o in options if _nfc(o).casefold() == match.group(1).casefold())
                found[option] = clause.strip()
    return next(iter(found.items())) if len(found) == 1 else None


def _only_code(text: str) -> str | None:
    """A bare code such as "DP2048" given as the whole answer."""
    match = re.fullmatch(r"\s*(?:it'?s\s+|it is\s+)?([A-Za-z]{1,5}[ -]?\d[A-Za-z0-9/-]*)\s*(?:है|hai)?\s*[.।!]?\s*", text, re.IGNORECASE)
    return match.group(1) if match else None


def extract_fields(text: str, pack: TaskPackSpec, step_id: str) -> list[dict]:
    """Values the worker clearly stated. Anything doubtful is left out so the worker is asked again."""
    text = _nfc(text)
    if re.search(r"\b(?:might|maybe|perhaps|approximately|around|shayad|lagbhag|kareeb|karib)\b|शायद|लगभग|करीब|क़रीब", text, re.IGNORECASE):
        return []
    if _CORRECTION.search(text):
        return []
    sentences = [s for s in re.split(r"(?<=[.?!।])(?<!\bno\.)\s+|\n+", text) if not _QUESTION.search(s) and not _ANOTHER_DAY.search(s)]
    found = []
    step = next((s for s in pack.steps if s.id == step_id), None)
    asked = [f for f in pack.fields if f.stepId == step_id and f.sourceKind != "calculated"]
    for field in pack.fields:
        if field.stepId != step_id or field.sourceKind == "calculated" or field.type not in ("number", "text", "enum"):
            continue
        # Longest first, so "serial number" wins over a shorter label it overlaps.
        labels = sorted({_nfc(x) for x in [field.label, field.id.replace("_", " "), *field.aliases]}, key=len,
                        reverse=True)
        if field.type == "enum":
            if choice := _choice(sentences, field, labels, len(asked) == 1):
                found.append({"fieldId": field.id, "value": choice[0], "unit": field.unit, "confidence": None,
                              "matchedText": choice[1], "rule": "allowed-option"})
            continue
        offers = [offer for sentence in sentences for offer in _field_matches(sentence, field, labels)]
        distinct = {re.sub(r"[\s-]", "", str(value)).casefold() for value, _ in offers}
        rule = "label-number" if field.type == "number" else "label-text"
        if not offers:
            if field.type == "number" and step and sum(f.type == "number" for f in asked) == 1:
                offers, rule = [o for o in [_only_number(sentences, field, step)] if o], "only-number"
            elif field.type == "text" and len(asked) == 1 and not field.pattern and (code := _only_code(text)):
                offers, rule = [(code, text.strip())], "only-code"
            distinct = {str(value) for value, _ in offers}
        if len(distinct) != 1:
            continue
        value, matched = offers[0]
        found.append({"fieldId": field.id, "value": value, "unit": field.unit, "confidence": None,
                      "matchedText": matched, "rule": rule})
    return found
