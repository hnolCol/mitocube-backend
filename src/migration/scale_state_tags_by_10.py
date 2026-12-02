"""
Migration: scale the submission state tags by 10.

The submission state enum now spaces its values by 10 so that intermediate
states can be added without reordering existing ones (e.g. the new
MEASURING_PAUSED = 25 sits between MEASURING = 20 and ANALYSIS = 30).
The previously paused state -1 was renamed to AWAITING_SAMPLES = -10 and
now means that the metadata have arrived but the samples are not yet
delivered to the facility.

This migration multiplies the stored submission state tags by 10:

- State nodes: (State {tag}) -> tag = tag * 10 and the name property
  (`s`) is refreshed from the current enum names.

State nodes for states that do not exist yet in the database
(e.g. AWAITING_SAMPLES, MEASURING_PAUSED) are created from the enum.
Existing IN_STATE relationships are unaffected since they point to the
State nodes themselves. The minimum state of attributes is enforced via
the REQUIRES_STATE relationships, which also point to the State nodes
and therefore do not need any adjustment.

Usage
-----
Run from the repository root with the database settings in place:

    PYTHONPATH=src python -m migration.scale_state_tags_by_10 --dry-run
    PYTHONPATH=src python -m migration.scale_state_tags_by_10

Use --dry-run first to see which state tags would be updated. Run this
once during the release, before any new submission is created with the
new state tags.
"""
import argparse

from neo4j import Result

from config.enums.states import SubmissionStatesEnums
from lib.database.Database import get_db


def get_state_tags(db) -> dict:
    """Returns the current state tags stored on the State nodes."""
    query = (
        "MATCH (state:State) "
        "RETURN state.tag AS tag ORDER BY state.tag "
    )
    r = db.connection.driver.execute_query(query, routing_="r", result_transformer_=Result.data)
    return r


def scale_state_tags(db) -> int:
    """Multiplies the tag of all State nodes by 10 and returns the number of updated nodes."""
    query = (
        "MATCH (state:State) "
        "WHERE state.tag IS NOT NULL "
        "SET state.tag = toInteger(state.tag) * 10 "
        "RETURN count(state) "
    )
    r = db.connection.driver.execute_query(query, routing_="w", result_transformer_=Result.value)
    return r[0]


def refresh_state_names(db) -> int:
    """Refreshes the name property (`s`) of all State nodes from the current
    enum and returns the number of updated nodes. This also renames the old
    PAUSED node to AWAITING_SAMPLES."""
    name_by_tag = " ".join(f"WHEN {state.value} THEN '{state.name}'" for state in SubmissionStatesEnums)
    query = (
        "MATCH (state:State) "
        "SET state.s = CASE state.tag "
        f"{name_by_tag} "
        "ELSE state.s END "
        "RETURN count(state) "
    )
    r = db.connection.driver.execute_query(query, routing_="w", result_transformer_=Result.value)
    return r[0]


def create_missing_states(db) -> int:
    """Creates State nodes for enum states that do not exist yet and returns the number of created nodes."""
    state_props = [{"tag": state.value, "s": state.name} for state in SubmissionStatesEnums]
    query = (
        "UNWIND $state_props AS props "
        "MERGE (state:State {tag : props.tag}) "
        "ON CREATE SET state.s = props.s "
        "RETURN count(state) "
    )
    r = db.connection.driver.execute_query(
        query, routing_="w", state_props=state_props, result_transformer_=Result.value
    )
    return r[0]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Scale the submission state tags by 10.")
    parser.add_argument("--dry-run", action="store_true", help="Only show what would be updated.")
    args = parser.parse_args()

    db = get_db()

    print("State nodes currently in the database:")
    for entry in get_state_tags(db):
        print(f"  tag = {entry['tag']} ({entry.get('s')})")

    if args.dry_run:
        print("Dry run: nothing was updated.")
    else:
        number_states = scale_state_tags(db)
        number_names = refresh_state_names(db)
        number_created = create_missing_states(db)
        print(f"Updated the tag of {number_states} State nodes, refreshed the name of {number_names} "
              f"State nodes and created {number_created} missing states.")
