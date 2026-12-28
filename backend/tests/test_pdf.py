import hashlib

import pypdfium2

from app.pdf import render_dossier


def test_nothing_runs_into_the_page_margin():
    # Only a drawn page shows this: fingerprints were cut off at the right edge while the text was all there.
    evidence = [dict(id=f"E-{hashlib.md5(kind.encode()).hexdigest()}", type=kind, stepId="count", quality="unchecked",
                     sha256=hashlib.sha256(kind.encode()).hexdigest()) for kind in ("document", "photo")]
    task = dict(title="Count", code="KA-1", site="Store", location="", packId="p", packVersion="1", synthetic=True,
                managerName="Manager", fields=dict(count=dict(value=12, state="confirmed", evidenceId=evidence[0]["id"])),
                calculations=[], evidence=evidence, validation=[], escalations=[],
                reviewer=dict(name="Manager", signedAt="2026-01-01T00:00:00+00:00", remarks="x" * 200))
    content = dict(generatedAt="2026-01-01T00:00:00+00:00", auditHead="a" * 64,
                   labels=dict(steps=dict(count="Record the count"), fields={}), task=task)
    for page in pypdfium2.PdfDocument(render_dossier(content, "Reviewed")):
        picture = page.render(scale=2).to_pil().convert("L")
        margin = picture.crop((picture.width - 68, 0, picture.width, picture.height))  # the last 12 mm
        assert margin.getextrema()[0] > 250
