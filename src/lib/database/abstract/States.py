from abc import ABC, abstractmethod
from typing import Dict, List, Optional

SUBMISSION_STATES = "submission"
PROCESSING_STATES = "processing"
STATE_KINDS = [SUBMISSION_STATES, PROCESSING_STATES]


class StatesABC(ABC):
    """Manages the user-editable state definitions (name, color) of the
    submission states and the sample processing states.

    The state tag itself is immutable and identifies the state everywhere:
    submissions reference their current and past states via IN_STATE
    relationships to State nodes, samples via IN_PROCESSING_STATE
    relationships to SampleProcessingState nodes. Names and colors are
    editable by admins; states that are referenced by any submission or
    sample (current or historical) can never be deleted.
    """

    @abstractmethod
    def list_states(self, kind: str) -> List[Dict]:
        """Returns all states of the given kind ('submission' or 'processing')
        as a list of {tag, name, color, in_use} dictionaries ordered by tag.
        Missing seed states are created from the enums and missing colors
        are backfilled from the enum colors, so that the list is always
        complete after a deployment."""

    @abstractmethod
    def get_state(self, kind: str, state_tag: int) -> Optional[Dict]:
        """Returns the state of the given kind as {tag, name, color} or None
        if it does not exist. Tags are coerced: values stored as strings are
        matched as well, the returned tag is always an integer."""

    @abstractmethod
    def add_state(self, kind: str, name: str, color: str, state_tag: int = None) -> Dict:
        """Creates a new state of the given kind and returns it as
        {tag, name, color}. The tag can be chosen by the admin (it determines
        the display order of the states) and must not be in use yet; if no tag
        is given it is allocated automatically (spaced by 10 above the highest
        existing tag). Raises a ValueError if the name or the tag is already
        in use."""

    @abstractmethod
    def update_state(self, kind: str, state_tag: int, name: str = None, color: str = None) -> Dict:
        """Updates the name and/or the color of a state and returns it as
        {tag, name, color}. The tag can never be changed. Raises a KeyError
        if the state does not exist and a ValueError if the new name is
        already in use."""

    @abstractmethod
    def delete_state(self, kind: str, state_tag: int) -> bool:
        """Deletes a state. Raises a KeyError if the state does not exist and
        a ValueError if the state node is not truly isolated: deletion is only
        possible when the node has no relationship at all, except (optionally)
        a created-by relationship to a User node. Any other reference (a
        submission, sample, attribute, ...) blocks the deletion. Returns True
        if the state was deleted."""

    @abstractmethod
    def count_usage(self, kind: str, state_tag: int) -> int:
        """Returns the number of submissions (kind='submission') or samples
        (kind='processing') that reference the state in their current or
        historical state relationships."""
