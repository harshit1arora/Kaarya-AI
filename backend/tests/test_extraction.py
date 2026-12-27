import json
from pathlib import Path

import pytest

from app.processing import extract_fields
from app.schemas import TaskPackSpec

PACK = TaskPackSpec.model_validate(json.loads((Path(__file__).parents[1] / "packs/synthetic-meter.json").read_text()))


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
