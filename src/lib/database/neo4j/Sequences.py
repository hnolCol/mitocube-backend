import hashlib
from typing import List, Optional
from neo4j import Driver, Result
from config.models.submissions.sequences import SubmissionSequenceResponseModel, normalize_sequence
from lib.database.abstract.Sequences import SequencesABC


class Neo4JSequences(SequencesABC):
    """Handles amino acid sequences in the Neo4J database.
    Sequence nodes are identified by a tag which is derived from a hash of the
    normalized sequence so identical sequences share the same node. Submissions
    are connected to sequences via HAS_SEQUENCE relationships."""

    def __init__(self, driver: Driver) -> None:
        self._driver = driver

    def create_tag(self, sequence: str) -> str:
        """Returns the sequence tag for a given sequence.
        The tag is a hash of the normalized sequence so identical
        sequences result in identical tags."""
        return "seq_" + hashlib.sha256(normalize_sequence(sequence).encode("utf-8")).hexdigest()

    def exists(self, tag: str) -> bool:
        query = (
            "MATCH (sequence:Sequence {tag : $tag}) "
            "RETURN sequence.tag AS tag "
        )
        r = self._driver.execute_query(query, routing_="r", tag=tag, result_transformer_=Result.value)
        return len(r) > 0

    def add_to_submission(self, submission_tag: str, sequence: str, user_tag: str = None, name: str = None) -> Optional[str]:
        """Adds a sequence to a submission via a HAS_SEQUENCE relationship.
        Returns the sequence tag or None if the submission was not found."""
        tag = self.create_tag(sequence)
        content = normalize_sequence(sequence)
        query = (
            "MATCH (submission:Submission {tag : $submission_tag}) "
            "MERGE (sequence:Sequence {tag : $tag}) "
            "ON CREATE SET "
            "    sequence.content = $content, "
            "    sequence.aa_length = size($content), "
            "    sequence.created_at = timestamp(), "
            "    sequence.user_tag = $user_tag "
            "MERGE (submission)-[has_sequence:HAS_SEQUENCE]->(sequence) "
            "ON CREATE SET has_sequence.created_at = timestamp(), has_sequence.user_tag = $user_tag "
            "SET has_sequence.name = $name "
            "RETURN sequence.tag AS tag "
        )
        r = self._driver.execute_query(
            query, routing_="w",
            submission_tag=submission_tag, tag=tag, content=content, user_tag=user_tag, name=name,
            result_transformer_=Result.value
        )
        return r[0] if len(r) > 0 else None

    def get(self, tag: str) -> Optional[SubmissionSequenceResponseModel]:
        query = (
            "MATCH (sequence:Sequence {tag : $tag}) "
            "RETURN sequence.tag AS tag, sequence.name AS name, sequence.content AS sequence, sequence.aa_length AS length "
        )
        r = self._driver.execute_query(query, routing_="r", tag=tag, result_transformer_=Result.data)
        if len(r) == 0:
            return None
        return SubmissionSequenceResponseModel(**r[0])

    def get_submission_sequences(self, submission_tag: str) -> List[SubmissionSequenceResponseModel]:
        query = (
            "MATCH (submission:Submission {tag : $submission_tag})-[has_sequence:HAS_SEQUENCE]->(sequence:Sequence) "
            "RETURN sequence.tag AS tag, has_sequence.name AS name, sequence.content AS sequence, sequence.aa_length AS length "
        )
        r = self._driver.execute_query(query, routing_="r", submission_tag=submission_tag, result_transformer_=Result.data)
        return [SubmissionSequenceResponseModel(**row) for row in r]

    def set_name(self, submission_tag: str, sequence_tag: str, name: str) -> bool:
        query = (
            "MATCH (submission:Submission {tag : $submission_tag})-[has_sequence:HAS_SEQUENCE]->(sequence:Sequence {tag : $sequence_tag}) "
            "SET has_sequence.name = $name "
            "RETURN sequence.tag AS tag "
        )
        r = self._driver.execute_query(
            query, routing_="w",
            submission_tag=submission_tag, sequence_tag=sequence_tag, name=name,
            result_transformer_=Result.value
        )
        return len(r) > 0

    def remove_from_submission(self, submission_tag: str, sequence_tag: str) -> bool:
        query = (
            "MATCH (submission:Submission {tag : $submission_tag})-[has_sequence:HAS_SEQUENCE]->(sequence:Sequence {tag : $sequence_tag}) "
            "DELETE has_sequence "
            "RETURN count(*) AS count "
        )
        r = self._driver.execute_query(
            query, routing_="w",
            submission_tag=submission_tag, sequence_tag=sequence_tag,
            result_transformer_=Result.value
        )
        return len(r) > 0 and r[0] > 0
