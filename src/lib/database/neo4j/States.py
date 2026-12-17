from typing import Dict, List, Optional

from neo4j import Driver, Result

from config.enums.states import SubmissionStatesEnums, SubmissionStateColors
from config.enums.sample_states import SampleProcessingStatesEnums, SampleProcessingStateColors
from lib.database.abstract.States import StatesABC, SUBMISSION_STATES, PROCESSING_STATES

KIND_CONFIG = {
    SUBMISSION_STATES: {
        "label": "State",
        "name_prop": "s",
        "enums": SubmissionStatesEnums,
        "colors": SubmissionStateColors,
        "usage_patterns": ["(source)-[:IN_STATE]->(state)"],
    },
    PROCESSING_STATES: {
        "label": "SampleProcessingState",
        "name_prop": "text",
        "enums": SampleProcessingStatesEnums,
        "colors": SampleProcessingStateColors,
        "usage_patterns": ["(sample:Sample)-[:IN_PROCESSING_STATE]->(state)"],
    },
}


class Neo4JStates(StatesABC):
    """Handles the state definitions (tag, name, color) in the Neo4J database.

    Submission states are stored as State nodes (name property `s`), sample
    processing states as SampleProcessingState nodes (name property `text`).
    Both get a `color` property. The state tags are integers spaced by 10;
    tags that entered the database as strings (e.g. from older imports) are
    matched via their string representation and always returned as integers.
    """

    def __init__(self, driver: Driver) -> None:
        self._driver = driver

    def _config(self, kind: str) -> Dict:
        if kind not in KIND_CONFIG:
            raise ValueError(f"Unknown state kind: {kind}")
        return KIND_CONFIG[kind]

    @staticmethod
    def _pattern_count(patterns: List[str]) -> str:
        if len(patterns) == 0:
            return "0"
        return " + ".join(f"size([{pattern} | 1])" for pattern in patterns)

    def _seed_states(self, kind: str) -> None:
        """Creates the enum seed states that do not exist yet and backfills
        missing colors of existing nodes. Names of existing nodes are never
        overwritten (they are admin-editable)."""
        config = self._config(kind)
        name_prop = config["name_prop"]
        state_props = [{"tag": int(state.value), "name": state.name, "color": config["colors"][state.name].value}
                       for state in config["enums"]]
        query = (
            "UNWIND $state_props AS props "
            f"MERGE (state:{config['label']} {{tag : props.tag}}) "
            f"ON CREATE SET state.{name_prop} = props.name, state.color = props.color, state.created_at = timestamp() "
            "ON MATCH SET state.color = coalesce(state.color, props.color) "
        )
        self._driver.execute_query(query, routing_="w", state_props=state_props, result_transformer_=Result.value)

    def _enum_fallback(self, kind: str, state_tag: int) -> Optional[Dict]:
        config = self._config(kind)
        try:
            state = config["enums"](int(state_tag))
        except (ValueError, TypeError):
            return None
        return {"tag": int(state.value), "name": state.name, "color": config["colors"][state.name].value}

    def list_states(self, kind: str) -> List[Dict]:
        """Returns all states of the given kind as {tag, name, color, in_use}
        ordered by tag. Missing seed states and colors are backfilled first."""
        config = self._config(kind)
        name_prop = config["name_prop"]
        self._seed_states(kind)
        query = (
            f"MATCH (state:{config['label']}) "
            f"RETURN toInteger(state.tag) AS tag, state.{name_prop} AS name, state.color AS color, "
            f"{self._pattern_count(config['usage_patterns'])} AS usage "
            "ORDER BY tag "
        )
        rows = self._driver.execute_query(query, routing_="r", result_transformer_=Result.data)
        states = []
        for row in rows:
            tag = row["tag"]
            if tag is None:
                continue
            fallback = self._enum_fallback(kind, tag)
            name = row["name"] or (fallback["name"] if fallback else None)
            color = row["color"] or (fallback["color"] if fallback else None)
            states.append({"tag": int(tag), "name": name, "color": color, "in_use": row["usage"] > 0})
        return states

    def _match_state(self, kind: str, state_tag) -> Optional[Dict]:
        """Matches a state node by its tag, accepting both integer and string
        representations of the tag, and returns {tag, name, color}."""
        config = self._config(kind)
        name_prop = config["name_prop"]
        query = (
            f"MATCH (state:{config['label']}) "
            "WHERE state.tag = $tag OR toString(state.tag) = $tag_str "
            f"RETURN toInteger(state.tag) AS tag, state.{name_prop} AS name, state.color AS color "
            "ORDER BY tag LIMIT 1 "
        )
        rows = self._driver.execute_query(
            query, routing_="r", tag=state_tag, tag_str=str(state_tag), result_transformer_=Result.data)
        if len(rows) == 0 or rows[0]["tag"] is None:
            return None
        row = rows[0]
        tag = int(row["tag"])
        fallback = self._enum_fallback(kind, tag)
        return {"tag": tag,
                "name": row["name"] or (fallback["name"] if fallback else None),
                "color": row["color"] or (fallback["color"] if fallback else None)}

    def get_state(self, kind: str, state_tag: int) -> Optional[Dict]:
        state = self._match_state(kind, state_tag)
        if state is not None:
            return state
        try:
            return self._enum_fallback(kind, int(state_tag))
        except (ValueError, TypeError):
            return None

    def _get_next_tag(self, kind: str) -> int:
        config = self._config(kind)
        enum_max = max(int(state.value) for state in config["enums"])
        query = f"MATCH (state:{config['label']}) RETURN max(toInteger(state.tag)) AS max_tag"
        rows = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value)
        max_tag = rows[0] if len(rows) > 0 and rows[0] is not None else None
        return max(max_tag if max_tag is not None else enum_max, enum_max) + 10

    def add_state(self, kind: str, name: str, color: str, state_tag: int = None) -> Dict:
        config = self._config(kind)
        name_prop = config["name_prop"]
        existing = self.list_states(kind)
        if any(state["name"].upper() == name.upper() for state in existing):
            raise ValueError(f"The state name {name} is already in use.")
        if state_tag is None:
            tag = self._get_next_tag(kind)
        else:
            tag = int(state_tag)
            if any(state["tag"] == tag for state in existing) or self._match_state(kind, tag) is not None:
                raise ValueError(f"The state tag {tag} is already in use.")
        query = (
            f"CREATE (state:{config['label']} {{tag : $tag, {name_prop} : $name, color : $color, created_at : timestamp()}}) "
            f"RETURN toInteger(state.tag) AS tag, state.{name_prop} AS name, state.color AS color "
        )
        rows = self._driver.execute_query(query, routing_="w", tag=tag, name=name, color=color,
                                          result_transformer_=Result.data)
        return {"tag": int(rows[0]["tag"]), "name": rows[0]["name"], "color": rows[0]["color"]}

    def update_state(self, kind: str, state_tag: int, name: str = None, color: str = None) -> Dict:
        config = self._config(kind)
        name_prop = config["name_prop"]
        state = self._match_state(kind, state_tag)
        if state is None:
            raise KeyError(f"The state {state_tag} does not exist.")
        if name is not None and name.upper() != state["name"].upper():
            existing = self.list_states(kind)
            if any(other["name"].upper() == name.upper() for other in existing):
                raise ValueError(f"The state name {name} is already in use.")
        set_clauses = []
        if name is not None:
            set_clauses.append(f"state.{name_prop} = $name")
        if color is not None:
            set_clauses.append("state.color = $color")
        if len(set_clauses) > 0:
            set_clauses.append("state.modified_at = timestamp()")
            query = (
                f"MATCH (state:{config['label']}) "
                "WHERE state.tag = $tag OR toString(state.tag) = $tag_str "
                f"SET {', '.join(set_clauses)} "
                f"RETURN toInteger(state.tag) AS tag, state.{name_prop} AS name, state.color AS color "
            )
            rows = self._driver.execute_query(
                query, routing_="w", tag=state["tag"], tag_str=str(state["tag"]), name=name, color=color,
                result_transformer_=Result.data)
            state = {"tag": int(rows[0]["tag"]), "name": rows[0]["name"], "color": rows[0]["color"]}
        return state

    def count_usage(self, kind: str, state_tag: int) -> int:
        config = self._config(kind)
        state = self._match_state(kind, state_tag)
        if state is None:
            return 0
        query = (
            f"MATCH (state:{config['label']}) "
            "WHERE state.tag = $tag OR toString(state.tag) = $tag_str "
            f"RETURN {self._pattern_count(config['usage_patterns'])} AS usage "
        )
        rows = self._driver.execute_query(
            query, routing_="r", tag=state["tag"], tag_str=str(state["tag"]), result_transformer_=Result.value)
        return rows[0] if len(rows) > 0 else 0

    def delete_state(self, kind: str, state_tag: int) -> bool:
        config = self._config(kind)
        state = self._match_state(kind, state_tag)
        if state is None:
            raise KeyError(f"The state {state_tag} does not exist.")
        # Deletion is only allowed for a truly isolated state node: the node
        # must have no relationship at all, except (optionally) a created-by
        # relationship to a User node. Any other reference (submissions,
        # samples, attributes, timelines, ...) blocks the deletion.
        query = (
            f"MATCH (state:{config['label']}) "
            "WHERE state.tag = $tag OR toString(state.tag) = $tag_str "
            "RETURN size([(state)-[rel]-(other) WHERE NOT (other:User) | 1]) AS references, "
            "size([(state)-[rel]-(other) | 1]) AS total "
        )
        rows = self._driver.execute_query(
            query, routing_="r", tag=state["tag"], tag_str=str(state["tag"]), result_transformer_=Result.value)
        references = rows[0] if len(rows) > 0 else 0
        if references > 0:
            raise ValueError("The state is referenced by a submission, sample or another node and can not be deleted.")
        delete_query = (
            f"MATCH (state:{config['label']}) "
            "WHERE state.tag = $tag OR toString(state.tag) = $tag_str "
            "DETACH DELETE state "
        )
        self._driver.execute_query(
            delete_query, routing_="w", tag=state["tag"], tag_str=str(state["tag"]), result_transformer_=Result.value)
        return True
