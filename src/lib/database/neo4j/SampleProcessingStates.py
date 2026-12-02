from typing import Dict, List, Optional
from neo4j import Driver, Result
from config.enums.sample_states import SampleProcessingStatesEnums
from lib.database.abstract.SampleProcessingStates import SampleProcessingStatesABC


class Neo4JSampleProcessingStates(SampleProcessingStatesABC):
    """Handles the sample processing states in the Neo4J database.
    The current processing state of a sample is the latest IN_PROCESSING_STATE
    relationship to a SampleProcessingState node (tag and text property). The
    full history is kept so that durations between states can be analyzed."""

    def __init__(self, driver: Driver) -> None:
        self._driver = driver

    def set_state(self, sample_tags: List[str], state: SampleProcessingStatesEnums, user_tag: str = None) -> List[str]:
        """Sets the processing state for a list of samples in bulk (e.g. a whole
        plate or all selected samples of a submission). Returns the tags of the
        samples that were updated. The SampleProcessingState nodes are created
        on the fly if they do not exist yet."""
        query = (
            "UNWIND $sample_tags AS sample_tag "
            "MATCH (sample:Sample {tag : sample_tag}) "
            "MERGE (state:SampleProcessingState {tag : $state_tag}) "
            "ON CREATE SET state.text = $state_text, state.created_at = timestamp() "
            "CREATE (sample)-[r:IN_PROCESSING_STATE]->(state) "
            "SET r.created_at = timestamp(), r.user_tag = $user_tag "
            "RETURN collect(sample.tag) AS updated_sample_tags "
        )
        r = self._driver.execute_query(
            query, routing_="w",
            sample_tags=list(sample_tags), state_tag=int(state), state_text=state.name, user_tag=user_tag,
            result_transformer_=Result.value)
        return r[0] if len(r) > 0 else []

    def get_state(self, sample_tag: str) -> Optional[SampleProcessingStatesEnums]:
        """Returns the current processing state of a sample or None if the
        sample has no processing state yet."""
        query = (
            "MATCH (sample:Sample {tag : $sample_tag})-[r:IN_PROCESSING_STATE]->(state:SampleProcessingState) "
            "RETURN state.tag AS state_tag ORDER BY r.created_at DESC LIMIT 1 "
        )
        r = self._driver.execute_query(query, routing_="r", sample_tag=sample_tag, result_transformer_=Result.value)
        if len(r) == 0 or r[0] is None:
            return None
        return SampleProcessingStatesEnums(r[0])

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

    def get_samples_in_state(self, submission_tag: str, state: SampleProcessingStatesEnums) -> List[str]:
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
            query, routing_="r", submission_tag=submission_tag, state_tag=int(state),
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
