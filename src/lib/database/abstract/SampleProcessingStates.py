from abc import ABC, abstractmethod
from typing import Dict, List, Optional


class SampleProcessingStatesABC(ABC):
    """Handles the sample processing states in the database.
    The processing state of a sample tracks its wet-lab processing between the
    submission states SUBMITTED and PROCESSED (e.g. lysed, digested, cleaned up).
    States are stored as a history of IN_PROCESSING_STATE relationships to
    SampleProcessingState nodes (tag and text property); the latest relationship
    is the current state. There is no enforced order: any state can be set at
    any time (e.g. a re-digest sets a sample back to DIGESTED)."""

    @abstractmethod
    def get_submission_tag(self, sample_tag: str) -> Optional[str]:
        """Returns the tag of the submission the sample belongs to or None if
        the sample does not exist."""

    @abstractmethod
    def set_state(self, sample_tags: List[str], state_tag: int, state_text: str = None, user_tag: str = None) -> List[str]:
        """Sets the processing state for a list of samples in bulk (e.g. a whole
        plate or all selected samples of a submission). Returns the tags of the
        samples that were updated. The SampleProcessingState nodes are created
        on the fly if they do not exist yet. The state is referenced by its
        immutable integer tag; the state_text is the current (admin-editable)
        name of the state and is only set when the node is created."""

    @abstractmethod
    def get_state(self, sample_tag: str) -> Optional[int]:
        """Returns the current processing state of a sample or None if the
        sample has no processing state yet."""

    @abstractmethod
    def get_state_history(self, sample_tag: str) -> List[Dict]:
        """Returns the complete processing state history of a sample (state_tag,
        state_text, created_at, user_tag) ordered by time."""

    @abstractmethod
    def get_samples_in_state(self, submission_tag: str, state_tag: int) -> List[str]:
        """Returns the tags of the samples of a submission whose latest processing
        state is the given state."""

    @abstractmethod
    def get_state_counts(self, submission_tag: str) -> Dict[int, int]:
        """Returns the number of samples of a submission per current processing state."""

    @abstractmethod
    def get_state_transitions(self, submission_tag: str = None) -> List[Dict]:
        """Returns the processing state transitions of all samples of a submission.
        For every sample the consecutive state pairs are returned:
        {sample_tag, from_state_tag, to_state_tag (None while the state is current),
        started_at, ended_at (None while the state is current), duration_days}.
        The first transition of a sample (arrival at the facility) has from_state_tag = None.
        If no submission tag is given, the transitions of all samples are returned."""

    @abstractmethod
    def get_heartbeat(self) -> List[Dict]:
        """Returns for every sample with a processing state its full processing state
        history together with its submission tag, e.g.
        {"sample_tag": str, "submission_tag": str, "created_at": float, "history": [{"state_tag": int, "since": float}]}.
        The history is ordered ascending by the state-change timestamp, the samples are
        ordered newest first. Excluded and lost samples are ignored."""
