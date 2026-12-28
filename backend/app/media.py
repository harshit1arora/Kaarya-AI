from __future__ import annotations

import io

from PIL import Image

_STARTS = {
    "image/jpeg": lambda c: c.startswith(b"\xff\xd8\xff"),
    "image/png": lambda c: c.startswith(b"\x89PNG\r\n\x1a\n"),
    "image/webp": lambda c: c.startswith(b"RIFF") and c[8:12] == b"WEBP",
    "application/pdf": lambda c: b"%PDF-" in c[:1024],
    "audio/webm": lambda c: c.startswith(b"\x1a\x45\xdf\xa3"),
    "audio/wav": lambda c: c.startswith(b"RIFF") and c[8:12] == b"WAVE",
    "audio/mpeg": lambda c: c.startswith(b"ID3") or (len(c) > 1 and c[0] == 0xFF and c[1] & 0xE0 == 0xE0),
    "audio/mp4": lambda c: c[4:8] == b"ftyp",
}


def real_type(content: bytes, mime: str) -> str:
    """Chat apps often save a PNG or WebP picture under a .jpg name. Trust the picture, not its name."""
    if mime.startswith("image/"):
        return next((kind for kind, starts in _STARTS.items() if kind.startswith("image/") and starts(content)), mime)
    return mime


def problem(content: bytes, mime: str) -> str | None:
    """Refuse files that are not what they claim, or too large to open safely.

    A damaged file of the right kind is kept and marked unreadable instead.
    """
    if not _STARTS[mime](content):
        return "This file is not a real photo, document or recording. Choose another one."
    if mime.startswith("image/"):
        try:
            with Image.open(io.BytesIO(content)) as image:  # reads the size only
                pixels = image.width * image.height
        except Image.DecompressionBombError:
            pixels = float("inf")
        except (OSError, ValueError):
            return None
        # JPEG can be opened at a reduced size, so phone photos up to 108 megapixels are fine.
        if pixels > (120_000_000 if mime == "image/jpeg" else 40_000_000):
            return "This picture is too large. Take it again at a lower resolution."
    return None
