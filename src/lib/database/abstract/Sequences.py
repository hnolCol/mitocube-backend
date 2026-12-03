from abc import ABC, abstractmethod
from typing import List, Optional
from config.models.submissions.sequences import SubmissionSequenceResponseModel


class SequencesABC(ABC):
    """Handles amino acid sequences in the database.
    Sequences are identified by a tag which is a hash of the normalized
    sequence, hence the same sequence always maps to the same node."""

    @abstractmethod
    def create_tag(self, sequence: str) -> str:
        """Returns the sequence tag for a given sequence.
        The tag is a hash of the normalized sequence so identical
        sequences result in identical tags."""

    @abstractmethod
    def exists(self, tag: str) -> bool:
        """Checks if a sequence with the given tag exists."""

    @abstractmethod
    def add_to_submission(self, submission_tag: str, sequence: str, user_tag: str = None, name: str = None) -> Optional[str]:
        """Adds a sequence to a submission via a HAS_SEQUENCE relationship.
        Returns the sequence tag or None if the submission was not found."""

    @abstractmethod
    def get(self, tag: str) -> Optional[SubmissionSequenceResponseModel]:
        """Returns the sequence with the given tag or None if it does not exist."""

    @abstractmethod
    def get_submission_sequences(self, submission_tag: str) -> List[SubmissionSequenceResponseModel]:
        """Returns all sequences attached to a submission."""

    @abstractmethod
    def set_name(self, submission_tag: str, sequence_tag: str, name: str) -> bool:
        """Sets the name of the sequence on the HAS_SEQUENCE relationship between
        the submission and the sequence."""

    @abstractmethod
    def remove_from_submission(self, submission_tag: str, sequence_tag: str) -> bool:
        """Removes the HAS_SEQUENCE relationship between a submission and a sequence."""
