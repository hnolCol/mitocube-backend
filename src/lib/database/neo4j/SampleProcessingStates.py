from typing import Dict, List, Optional
from neo4j import Driver, Result
from lib.database.abstract.SampleProcessingStates import SampleProcessingStatesABC


class Neo4JSampleProcessingStates(SampleProcessingStatesABC):
    """Handles the sample processing states in the Neo4J database.
    The current processing state of a sample is the latest IN_PROCESSING_STATE
    relationship to a SampleProcessingState node (tag and text property). The
    full history is kept so that durations between states can be analyzed."""

    def __init__(self, driver: Driver) -> None:
        self._driver = driver

    def get_submission_tag(self, sample_tag: str) -> Optional[str]:
        """Returns the tag of the submission the sample belongs to or None if
        the sample does not exist."""
        query = (
            "MATCH (submission:Submission)-[:HAS_SAMPLE]->(sample:Sample {tag : $sample_tag}) "
            "RETURN submission.tag AS submission_tag"
        )
        r = self._driver.execute_query(query, routing_="r", sample_tag=sample_tag, result_transformer_=Result.value)
        return r[0] if len(r) > 0 else None

    def set_state(self, sample_tags: List[str], state_tag: int, state_text: str = None, user_tag: str = None) -> List[str]:
        """Sets the processing state for a list of samples in bulk (e.g. a whole
        plate or all selected samples of a submission). Returns the tags of the
        samples that were updated. The SampleProcessingState nodes are created
        on the fly if they do not exist yet."""
        query = (
            "UNWIND $sample_tags AS sample_tag "
            "MATCH (sample:Sample {tag : sample_tag}) "
            "MERGE (state:SampleProcessingState {tag : $state_tag}) "
            "ON CREATE SET state.text = $state_text, state.created_at = timestamp() "
            "ON MATCH SET state.text = coalesce(state.text, $state_text) "
            "CREATE (sample)-[r:IN_PROCESSING_STATE]->(state) "
            "SET r.created_at = timestamp(), r.user_tag = $user_tag "
            "RETURN collect(sample.tag) AS updated_sample_tags "
        )
        r = self._driver.execute_query(
            query, routing_="w",
            sample_tags=list(sample_tags), state_tag=int(state_tag), state_text=state_text, user_tag=user_tag,
            result_transformer_=Result.value)
        return r[0] if len(r) > 0 else []

    def get_state(self, sample_tag: str) -> Optional[int]:
        """Returns the current processing state of a sample or None if the
        sample has no processing state yet. The tag is returned as an integer,
        also when it is stored as a string in the database."""
        query = (
            "MATCH (sample:Sample {tag : $sample_tag})-[r:IN_PROCESSING_STATE]->(state:SampleProcessingState) "
            "RETURN state.tag AS state_tag ORDER BY r.created_at DESC LIMIT 1 "
        )
        r = self._driver.execute_query(query, routing_="r", sample_tag=sample_tag, result_transformer_=Result.value)
        if len(r) == 0 or r[0] is None:
            return None
        return int(r[0])

    def get_state_history(self, sample_tag: str) -> List[Dict]:
        """Returns the complete processing state history of a sample (state_tag,
        state_text, created_at, user_tag) ordered by time."""
        query = (
            "MATCH (sample:Sample {tag : $sample_tag})-[r:IN_PROCESSING_STATE]->(state:SampleProcessingState) "
            "RETURN state.tag AS state_tag, state.text AS state_text, "
            "r.created_at AS created_at, r.user_tag AS user_tag "
            "ORDER BY r.created_at ASC "
        )
        r = self._driver.execute_query(query, routing_="r", sample_tag=sample_tag, result_transformer_=Result.data)
        return r

    def get_samples_in_state(self, submission_tag: str, state_tag : int) -> List[str]:
        """Returns the tags of the samples of a submission whose latest processing
        state is the given state."""
        query = (
            "MATCH (submission:Submission {tag : $submission_tag})-[:HAS_SAMPLE]->(sample:Sample) "
            "CALL (sample) { "
            "    MATCH (sample)-[r:IN_PROCESSING_STATE]->(state:SampleProcessingState) "
            "    RETURN state.tag AS state_tag ORDER BY r.created_at DESC LIMIT 1 "
            "} "
            "WITH sample WHERE state_tag = $state_tag "
            "RETURN sample.tag "
        )
        return self._driver.execute_query(
            query, routing_="r", submission_tag=submission_tag, state_tag=int(state_tag),
            result_transformer_=Result.value)

    def get_state_counts(self, submission_tag: str) -> Dict[int, int]:
        """Returns the number of samples of a submission per current processing state."""
        query = (
            "MATCH (submission:Submission {tag : $submission_tag})-[:HAS_SAMPLE]->(sample:Sample) "
            "CALL (sample) { "
            "    MATCH (sample)-[r:IN_PROCESSING_STATE]->(state:SampleProcessingState) "
            "    RETURN state.tag AS state_tag ORDER BY r.created_at DESC LIMIT 1 "
            "} "
            "RETURN state_tag, count(sample) AS count "
        )
        r = self._driver.execute_query(query, routing_="r", submission_tag=submission_tag, result_transformer_=Result.data)
        return {entry["state_tag"]: entry["count"] for entry in r}

    def get_state_transitions(self, submission_tag: str = None) -> List[Dict]:
        """Returns the processing state transitions of all samples of a submission.
        For every sample the consecutive state pairs are returned:
        {sample_tag, from_state_tag, to_state_tag (None while the state is current),
        started_at, ended_at (None while the state is current), duration_days}.
        The first transition of a sample (arrival at the facility) has from_state_tag = None.
        If no submission tag is given, the transitions of all samples are returned."""
        if submission_tag is not None:
            match_clause = "MATCH (submission:Submission {tag : $submission_tag})-[:HAS_SAMPLE]->(sample:Sample) "
        else:
            match_clause = "MATCH (submission:Submission)-[:HAS_SAMPLE]->(sample:Sample) "
        query = (
            match_clause +
            "OPTIONAL MATCH (sample)-[r:IN_PROCESSING_STATE]->(state:SampleProcessingState) "
            "WHERE r.created_at IS NOT NULL "
            "WITH sample, state, r ORDER BY r.created_at ASC, state.tag ASC "
            "WITH sample, [rel IN collect({state_tag : state.tag, at : r.created_at}) WHERE rel.state_tag IS NOT NULL] AS states "
            "UNWIND range(-1, size(states) - 1) AS i "
            "WITH sample, states, states[i] AS current, "
            "     CASE WHEN i < size(states) - 1 THEN states[i + 1] ELSE null END AS next "
            "WITH sample, current, next WHERE current IS NOT NULL OR next IS NOT NULL "
            "RETURN sample.tag AS sample_tag, "
            "current.state_tag AS from_state_tag, next.state_tag AS to_state_tag, "
            "current.at AS started_at, next.at AS ended_at "
            "ORDER BY sample.tag ASC, started_at ASC "
        )
        r = self._driver.execute_query(query, routing_="r", submission_tag=submission_tag, result_transformer_=Result.data)
        transitions = []
        for entry in r:
            duration_days = None
            if entry.get("ended_at") is not None and entry.get("started_at") is not None:
                duration_days = round((entry["ended_at"] - entry["started_at"]) / 86400000, 2)
            transitions.append({**entry, "duration_days": duration_days})
        return transitions

    def get_heartbeat(self) -> List[Dict]:
        """Returns for every sample with a processing state its full processing state
        history together with its submission tag, e.g.
        {"sample_tag": str, "submission_tag": str, "created_at": float, "history": [{"state_tag": int, "since": float}]}.
        The history is ordered ascending by the state-change timestamp, the samples are
        ordered newest first. Excluded and lost samples are ignored."""
        query = (
            "MATCH (submission:Submission)-[:HAS_SAMPLE]->(sample:Sample) "
            "WHERE coalesce(sample.excluded, false) = false AND coalesce(sample.lost, false) = false "
            "MATCH (sample)-[r:IN_PROCESSING_STATE]->(state:SampleProcessingState) "
            "WHERE r.created_at IS NOT NULL "
            "WITH sample, submission, [rel IN collect({state_tag : state.tag, since : r.created_at}) WHERE rel.state_tag IS NOT NULL] AS history "
            "WITH sample, submission, history ORDER BY sample.tag ASC "
            "RETURN {sample_tag : sample.tag, submission_tag : submission.tag, "
            "created_at : head([e IN history | e.since]), history : history} AS heartbeat "
        )
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value)
        for entry in r:
            entry["history"] = sorted(entry["history"], key=lambda rel: rel["since"])
            entry["created_at"] = entry["history"][0]["since"] if len(entry["history"]) > 0 else None
        return sorted(r, key=lambda entry: (-(entry["created_at"] or 0), entry["sample_tag"]))
