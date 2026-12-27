import io

from PIL import Image

from app.media import valid_upload


def test_upload_rejects_spoofed_mime_and_oversized_pixels():
    assert not valid_upload(b"<script>alert(1)</script>", "image/png")
    assert not valid_upload(b"%PDF-1.7", "image/jpeg")
    assert not valid_upload(b"RIFF0000WEBP", "audio/wav")
    image = Image.new("RGB", (2, 2), "white")
    output = io.BytesIO()
    image.save(output, "PNG")
    assert valid_upload(output.getvalue(), "image/png")
    assert not valid_upload(output.getvalue(), "application/pdf")
