import sys
from pathlib import Path

import pytest

SRC_DIR = Path(__file__).resolve().parents[2] / "src"
sys.path.insert(0, str(SRC_DIR))

from fastapi import HTTPException

from config.models.states import StateInsertModel, StateUpdateModel
from lib.database.abstract.States import STATE_KINDS, PROCESSING_STATES, SUBMISSION_STATES
from services.states import coerce_state_tag, normalize_state_name, validate_state_color, validate_state_kind


def test_coerce_state_tag_accepts_ints_and_numeric_strings():
    assert coerce_state_tag(20) == 20
    assert coerce_state_tag("20") == 20
    assert coerce_state_tag(" 30 ") == 30


def test_coerce_state_tag_rejects_non_numeric_tags():
    with pytest.raises(HTTPException) as error:
        coerce_state_tag("PUBLISHED")
    assert error.value.status_code == 400


def test_normalize_state_name():
    assert normalize_state_name("measuring paused") == "MEASURING_PAUSED"
    assert normalize_state_name("  DIGESTED ") == "DIGESTED"
    with pytest.raises(HTTPException):
        normalize_state_name("   ")


def test_validate_state_color():
    assert validate_state_color("#558ba4") == "#558ba4"
    assert validate_state_color(" #FFFFFF ") == "#FFFFFF"
    for invalid in ["558ba4", "#fff", "#zzzzzz", None, 20]:
        with pytest.raises(HTTPException):
            validate_state_color(invalid)


def test_validate_state_kind():
    assert validate_state_kind(SUBMISSION_STATES) == SUBMISSION_STATES
    assert validate_state_kind(PROCESSING_STATES) == PROCESSING_STATES
    assert set(STATE_KINDS) == {SUBMISSION_STATES, PROCESSING_STATES}
    with pytest.raises(HTTPException):
        validate_state_kind("instrument")


def test_state_insert_model_normalizes_and_validates():
    model = StateInsertModel(name="  measuring paused ", color="#123456")
    assert model.name == "MEASURING_PAUSED"
    assert model.color == "#123456"
    with pytest.raises(Exception):
        StateInsertModel(name="", color="#123456")
    with pytest.raises(Exception):
        StateInsertModel(name="VALID", color="red")


def test_state_update_model_allows_partial_updates():
    model = StateUpdateModel(name="done")
    assert model.name == "DONE"
    assert model.color is None
    model = StateUpdateModel(color="#000000")
    assert model.name is None
    assert model.color == "#000000"
