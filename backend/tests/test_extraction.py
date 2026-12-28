import json
from pathlib import Path

import pytest

from app.processing import extract_fields, vision_value
from app.schemas import TaskPackSpec

PACK = TaskPackSpec.model_validate(json.loads((Path(__file__).parents[1] / "packs/synthetic-meter.json").read_text(encoding="utf-8")))


def values(text, step):
    return [item["value"] for item in extract_fields(text, PACK, step)]


@pytest.mark.parametrize("spoken,expected", [
    ("4521", 4521), ("4,521", 4521), ("1,23,456 kWh", 123456), ("4521.", 4521), ("-5", -5),
    ("four thousand five hundred", 4500), ("four thousand five hundred and twenty one", 4521),
    ("forty five hundred", 4500), ("4 thousand 500", 4500), ("one lakh twenty thousand", 120000),
    ("seventy-eight", 78), ("twelve", 12), ("four five two one", 4521), ("thirteen point four", 13.4),
])
def test_whole_number_is_read(spoken, expected):
    assert values(f"The meter reading is {spoken}", "reading") == [expected]


@pytest.mark.parametrize("spoken", ["45 21", "sixteen twenty", "four double five", "hundred hundred"])
def test_ambiguous_number_is_not_guessed(spoken):
    assert values(f"The meter reading is {spoken}", "reading") == []


@pytest.mark.parametrize("text", [
    "The meter serial number is M42.", "Meter serial is M42", "The serial number is M42",
    "meter serial no. M42", "meter serial number M42 है",
])
def test_serial_excludes_label_words(text):
    assert values(text, "identity") == ["M42"]


@pytest.mark.parametrize("text,expected", [
    ("The old reading was 3000 and the reading is 4521", [4521]),
    ("पिछली रीडिंग 3000 थी, मीटर रीडिंग 4521 है", [4521]),
    ("reading is 4521 and the meter reading is 4521", [4521]),
    ("मीटर रीडिंग 4521 है", [4521]),
    ("रीडिंग चार हज़ार पाँच सौ है", [4500]),
    ("रीडिंग चार हजार पांच सौ पच्चीस", [4525]),
    ("The meter reading is 4521. Is it safe?", [4521]),
    ("The seal is not broken and the reading is 4521", [4521]),
])
def test_reading_in_messy_speech(text, expected):
    assert values(text, "reading") == expected


@pytest.mark.parametrize("text", [
    "The meter reading is not 4521", "reading 4521 नहीं है", "Reading is 4521, sorry, 4512",
    "Reading is 4521, actually 4512", "reading is 4521 or 4512", "reading is 4521 and the reading is 4512",
    "Is the meter reading 4521?", "What is the reading, 4521?", "The previous reading was 3000",
    "रीडिंग साढ़े चार हज़ार है", "रीडिंग चार हज़ार ढाई सौ",
])
def test_unsure_reading_asks_again(text):
    assert values(text, "reading") == []


@pytest.mark.parametrize("text,expected", [
    ("serial number is M42 and the seal is broken", ["M42"]),
    ("serial number is M 42", ["M 42"]),
    ("serial number is M-42.", ["M-42"]),
    ("मीटर सीरियल नंबर M42 है", ["M42"]),
    ("meter serial M-42. Is this meter safe to leave?", ["M-42"]),
])
def test_serial_in_messy_speech(text, expected):
    assert values(text, "identity") == expected


@pytest.mark.parametrize("text", [
    "The serial number is not M42", "the serial number is missing", "serial number is unreadable",
    "what is the serial number?", "serial number is M42, sorry, M43", "serial number is M 42 17",
])
def test_unsure_serial_asks_again(text):
    assert values(text, "identity") == []


def test_pack_without_a_pattern_still_rejects_non_values():
    plain = PACK.model_copy(deep=True)
    plain.fields[0].pattern = None
    for text in ("serial number is missing", "serial number is not M42", "what is the serial number?"):
        assert extract_fields(text, plain, "identity") == []


@pytest.mark.parametrize("text", [
    "reading is 4521 no 4512", "reading was 4521 yesterday", "last week the meter reading was 4521",
])
def test_bare_correction_or_old_day_asks_again(text):
    assert values(text, "reading") == []


def test_serial_no_is_the_same_as_serial_number():
    assert values("serial no. is AB-1234-C", "identity") == ["AB-1234-C"]
    assert values("serial number M42, no leaks", "identity") == ["M42"]


# Transcripts Sarvam actually returned: Hindi ends with a danda, and "twentyone" comes out as one word.
@pytest.mark.parametrize("text,step,expected", [
    ("Meter serial number M42 है।", "identity", ["M42"]),
    ("रीडिंग चार हज़ार पाँच सौ है।", "reading", [4500]),
    ("रीडिंग चार हज़ार।", "reading", [4000]),
    ("Old reading was three thousand. The reading is four thousand five hundred and twentyone.", "reading", [4521]),
    ("Old reading was three thousand, the reading is four thousand five hundred and twentyone.", "reading", [4521]),
])
def test_real_transcripts(text, step, expected):
    assert values(text, step) == expected


def test_unrecognised_tail_of_a_number_is_not_dropped():
    assert values("The reading is four thousand five hundred and twentyish", "reading") == []


def test_joined_compound_later_in_the_sentence():
    assert values("reading is 500 and twentyone meters were checked", "reading") != [521]
    assert values("reading is twentyone, checked at bay thirtytwo", "reading") == [21]

SPOKEN_PACK = TaskPackSpec.model_validate(dict(
    id="spoken", version="1", title="Spoken",
    steps=[dict(id="count", order=1, title="Count the boxes", fieldIds=["seen", "seal"]),
           dict(id="slip", order=2, title="Read the packing list", fieldIds=["listed"]),
           dict(id="flow", order=3, title="Describe the flow", fieldIds=["flow"]),
           dict(id="tag", order=4, title="Find the tag", fieldIds=["tag"])],
    fields=[dict(id="seen", label="Boxes received", type="number", unit="boxes", stepId="count"),
            dict(id="seal", label="Packaging", type="enum", enumOptions=["Intact", "Damaged"], stepId="count"),
            dict(id="listed", label="Expected boxes", type="number", unit="boxes", stepId="slip"),
            dict(id="flow", label="Observed flow", type="enum", enumOptions=["Drip", "Steady stream", "No visible flow"],
                 stepId="flow"),
            dict(id="tag", label="Fixture tag", type="text", stepId="tag")]))


def spoken(text, step):
    return {x["fieldId"]: x["value"] for x in extract_fields(text, SPOKEN_PACK, step)}


@pytest.mark.parametrize("text,step,expected", [
    ("22.", "count", {"seen": 22}),
    ("I can see twenty-two boxes.", "count", {"seen": 22}),
    ("22 boxes मिले हैं और packaging intact है।", "count", {"seen": 22, "seal": "Intact"}),
    ("22 डिब्बे हैं", "count", {"seen": 22}),
    ("22 boxes mile hain aur packaging intact hai.", "count", {"seen": 22, "seal": "Intact"}),
    ("22 dibbe hain", "count", {"seen": 22}),
    ("6 boxes and the packaging is damaged, yes.", "count", {"seen": 6, "seal": "Damaged"}),
    ("The packing list says 24 boxes.", "slip", {"listed": 24}),
    ("It is a steady stream.", "flow", {"flow": "Steady stream"}),
    ("पानी drip हो रहा है।", "flow", {"flow": "Drip"}),
    ("no visible flow", "flow", {"flow": "No visible flow"}),
    ("FX17.", "tag", {"tag": "FX17"}),
    ("Fixture tag FX17 है।", "tag", {"tag": "FX17"}),
])
def test_natural_answers_are_read(text, step, expected):
    assert spoken(text, step) == expected


@pytest.mark.parametrize("text,step", [
    ("Step 3 is done", "count"), ("I will count in 5 minutes", "count"), ("There are 2 damaged boxes", "count"),
    ("There should be 24 boxes", "count"), ("The list says 24 boxes", "count"), ("24 or 25 boxes", "count"),
    ("It is not 24 boxes", "count"), ("24 boxes नहीं हैं", "count"), ("Rack 4 has the boxes", "count"),
    ("20 boxes here and 4 boxes there", "count"), ("half of 18 boxes", "count"), ("2 dozen boxes", "count"),
    ("Is it 24 boxes?", "count"), ("3 people are here", "count"), ("24-B boxes", "count"),
    ("packaging is not intact", "count"), ("packaging intact नहीं है", "count"), ("The box is damaged", "count"),
    ("packaging is included", "count"), ("It is not a steady stream", "flow"), ("Is it a drip?", "flow"),
    ("22 boxes nahin hain", "count"), ("shayad 22 boxes hain", "count"), ("2 boxes toote hain", "count"),
    ("22 boxes hone chahiye", "count"), ("packaging intact nahin hai", "count"),
    ("I cannot tell", "flow"), ("It is on shelf 4", "tag"),
])
def test_doubtful_natural_answers_ask_again(text, step):
    assert spoken(text, step) == {}


def test_photo_values_must_fit_the_checklist():
    seal = next(f for f in SPOKEN_PACK.fields if f.id == "seal")
    tag = next(f for f in SPOKEN_PACK.fields if f.id == "tag")
    assert vision_value(seal, "intact") == "Intact"
    assert vision_value(seal, "slightly open") is None
    assert vision_value(tag, " FX-17 ") == "FX-17"
    assert vision_value(tag, "  ") is None and vision_value(tag, None) is None


def test_spoken_code_matches_the_printed_one():
    from app.service import same_text
    assert same_text("SW-6A", "SW6A") and same_text("SW-6A", "sw 6a") and same_text("Intact", "intact")
    assert not same_text("SW-6A", "SW6B") and not same_text("1-23", "12-3") and not same_text("SW-6A", "SW-6")
