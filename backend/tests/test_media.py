import io

from PIL import Image, ImageDraw

from app import media, processing


def picture(size, kind):
    output = io.BytesIO()
    Image.new("L", size, "white").save(output, kind)
    return output.getvalue()


def test_files_must_be_what_they_claim():
    png = picture((20, 20), "PNG")
    assert media.problem(png, "image/png") is None
    assert media.problem(png[:40], "image/png") is None  # damaged, so kept and marked unreadable
    assert media.real_type(png, "image/jpeg") == "image/png"  # a real picture under the wrong name
    assert media.real_type(b"<script>", "image/jpeg") == "image/jpeg"
    for content, mime in ((b"<script>alert(1)</script>", "image/png"), (b"%PDF-1.7", "image/jpeg"), (png, "application/pdf"),
                          (b"RIFF0000WEBP", "audio/wav"), (b"", "audio/mp4"), (b"\x00" * 20, "audio/webm")):
        assert "not a real" in media.problem(content, mime)


def test_phone_photos_fit_but_huge_pictures_do_not():
    photo = picture((8192, 6144), "JPEG")  # 50 megapixels
    assert media.problem(photo, "image/jpeg") is None
    assert processing.image_quality(photo)["verdict"] in ("glare", "blurred")
    assert "too large" in media.problem(picture((8192, 6144), "PNG"), "image/png")


def test_white_pages_are_not_mistaken_for_glare():
    def page(ink, lines):
        image = Image.new("L", (900, 1200), 255)
        draw = ImageDraw.Draw(image)
        for line in range(lines):
            draw.text((60, 60 + line * 60), "Fitting count: 24   Checked by site team", fill=ink, font_size=30)
        output = io.BytesIO()
        image.save(output, format="PNG")
        return processing.image_quality(output.getvalue())
    for lines in (2, 6, 15):
        assert page(0, lines)["verdict"] == "good", page(0, lines)
        assert page(238, lines)["verdict"] in ("glare", "blurred"), page(238, lines)
