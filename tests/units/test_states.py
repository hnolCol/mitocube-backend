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


class _FakeResult:
    """Returns one row per execute_query call, in order."""

    def __init__(self, rows):
        self._rows = list(rows)

    def pop(self):
        return self._rows.pop(0) if len(self._rows) > 0 else []


class _FakeDriver:
    def __init__(self, rows):
        self.result = _FakeResult(rows)
        self.queries = []

    def execute_query(self, query, routing_=None, result_transformer_=None, **kwargs):
        self.queries.append(query)
        return self.result.pop()


class _StubStates:
    """Neo4JStates with the tag lookup and seeding replaced by stubs so the
    deletion logic can be tested without a database."""

    def __init__(self, rows):
        from lib.database.neo4j.States import Neo4JStates, KIND_CONFIG
        self._inner = Neo4JStates.__new__(Neo4JStates)
        self._inner._driver = _FakeDriver(rows)
        self._inner._config = lambda kind: KIND_CONFIG[kind]
        self._inner._match_state = lambda kind, tag: {"tag": int(tag), "name": "X", "color": "#000000"}
        self._inner._seed_states = lambda kind: None

    def __getattr__(self, name):
        return getattr(self._inner, name)


def test_delete_state_blocked_by_any_non_user_relationship():
    from lib.database.abstract.States import SUBMISSION_STATES
    states = _StubStates([[2]])  # 2 relationships to non-User nodes (e.g. IN_STATE, REQUIRES_STATE)
    with pytest.raises(ValueError):
        states.delete_state(kind=SUBMISSION_STATES, state_tag=20)
    assert all("DETACH DELETE" not in query for query in states._inner._driver.queries)


def test_delete_state_blocked_by_single_non_user_relationship():
    from lib.database.abstract.States import PROCESSING_STATES
    states = _StubStates([[1]])  # a single IN_PROCESSING_STATE reference
    with pytest.raises(ValueError):
        states.delete_state(kind=PROCESSING_STATES, state_tag=50)


def test_delete_state_allows_only_user_relationships():
    from lib.database.abstract.States import SUBMISSION_STATES
    states = _StubStates([[0]])  # all relationships (if any) point to User nodes
    assert states.delete_state(kind=SUBMISSION_STATES, state_tag=20) is True
    assert any("DETACH DELETE" in query for query in states._inner._driver.queries)
    isolation_query = states._inner._driver.queries[0]
    assert "WHERE NOT (other:User)" in isolation_query
    assert "(state)-[rel]-(other)" in isolation_query


def test_delete_state_unknown_state_raises_keyerror():
    from lib.database.abstract.States import SUBMISSION_STATES
    from lib.database.neo4j.States import Neo4JStates, KIND_CONFIG
    states = Neo4JStates.__new__(Neo4JStates)
    states._driver = _FakeDriver([])
    states._config = lambda kind: KIND_CONFIG[kind]
    states._match_state = lambda kind, tag: None
    states._seed_states = lambda kind: None
    with pytest.raises(KeyError):
        states.delete_state(kind=SUBMISSION_STATES, state_tag=999)


def test_state_insert_model_accepts_optional_tag():
    model = StateInsertModel(name="measuring paused", color="#123456", tag=25)
    assert model.tag == 25
    assert model.name == "MEASURING_PAUSED"
    model = StateInsertModel(name="done", color="#123456")
    assert model.tag is None


def _states_stub(existing):
    from lib.database.neo4j.States import Neo4JStates, KIND_CONFIG
    states = Neo4JStates.__new__(Neo4JStates)
    states._driver = _FakeDriver([[{"tag": 25, "name": "NEW_STATE", "color": "#123456"}]])
    states._config = lambda kind: KIND_CONFIG[kind]
    states._seed_states = lambda kind: None
    states.list_states = lambda kind: existing
    states._get_next_tag = lambda kind: 70
    states._match_state = lambda kind, tag: (
        next((entry for entry in existing if entry["tag"] == tag), None))
    return states


def test_add_state_with_chosen_tag():
    from lib.database.abstract.States import SUBMISSION_STATES
    states = _states_stub([{"tag": 20, "name": "MEASURING", "color": "#000000"}])
    state = states.add_state(kind=SUBMISSION_STATES, name="NEW_STATE", color="#123456", state_tag=25)
    assert state == {"tag": 25, "name": "NEW_STATE", "color": "#123456"}


def test_add_state_rejects_tag_already_in_use():
    from lib.database.abstract.States import SUBMISSION_STATES
    states = _states_stub([{"tag": 20, "name": "MEASURING", "color": "#000000"}])
    with pytest.raises(ValueError):
        states.add_state(kind=SUBMISSION_STATES, name="NEW_STATE", color="#123456", state_tag=20)


def test_add_state_allocates_tag_when_not_given():
    from lib.database.abstract.States import SUBMISSION_STATES
    states = _states_stub([{"tag": 20, "name": "MEASURING", "color": "#000000"}])
    states.add_state(kind=SUBMISSION_STATES, name="NEW_STATE", color="#123456")
    assert "70" in states._driver.queries[0] or "$tag" in states._driver.queries[0]
