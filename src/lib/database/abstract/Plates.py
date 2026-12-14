from abc import ABC, abstractmethod
from typing import List, Optional, Tuple

from config.models.plates import PlateInsertModel, PlateModel, PlateOptionsModel, PlateAttributeOptionsModel, PlateRunlistModel, PlateSubmissionModel, PlateSubmissionsLayoutModel


class PlatesABC(ABC):
    """Handles physical well plates in which samples are stored in the lab."""

    @abstractmethod
    def exists(self, tag : str) -> bool:
        "Checks if a plate with the given tag exists."

    @abstractmethod
    def name_exists(self, name : str) -> bool:
        "Checks if a plate with the given name exists (case insensitive)."

    @abstractmethod
    def next_name(self, rows : int, columns : int) -> str:
        "Suggests the next free plate name for a format, e.g. 'P-96-004'."

    @abstractmethod
    def get_options(self) -> PlateOptionsModel:
        """Returns all attributes of the storage attribute group with their selectable traits for
        creating a plate. An attribute that is also part of the mandatory attribute group is
        flagged with mandatory."""

    @abstractmethod
    def insert(self, plate : PlateInsertModel, user_tag : str) -> str:
        """Inserts a new plate and links the selected traits as condition applications.

        Raises
        ------
        ValueError
            If the name exists already or a trait does not belong to its attribute.
        """

    @abstractmethod
    def get(self, tag : str) -> Optional[PlateModel]:
        "Returns the plate or None if not found."

    @abstractmethod
    def list(self) -> List[PlateModel]:
        "Returns all plates, newest first."

    @abstractmethod
    def list_by_submission(self, submission_tag : str) -> List[PlateModel]:
        "Returns all plates on which the submission was measured (via any runlist), newest first."

    @abstractmethod
    def search(self, search : Optional[str] = None, user_tag : Optional[str] = None,
               submission_tag : Optional[str] = None, runlist_tag : Optional[str] = None,
               trait_tags : Optional[List[str]] = None,
               created_after : Optional[float] = None, created_before : Optional[float] = None,
               limit : int = 50, offset : int = 0) -> List[PlateModel]:
        """Searches plates by the given filters, newest first. All provided filters are combined
        with AND semantics. The free text *search* is split into tokens which must all match
        (AND per token) against: the plate name, the firstname/lastname of the plate creator,
        the firstname/lastname of the creators of the submissions measured on the plate, the
        tag/label/title of those submissions and the tags of the runlists using the plate."""

    @abstractmethod
    def get_search_options(self) -> List[PlateAttributeOptionsModel]:
        """Returns the storage attributes with the traits that are used by at least one plate,
        ordered by attribute text then trait text."""

    @abstractmethod
    def get_occupied_positions(self, tag : str) -> List[Tuple[int, int, str]]:
        """Returns (row_index, column_index, position) of all occupied wells of the plate: the
        wells holding a runlist run and the wells blocked by executions of modular procedures
        (running executions block both their sides; finished ones keep output wells blocked
        unless released)."""

    @abstractmethod
    def get_runlists(self, tag : str) -> List[PlateRunlistModel]:
        "Returns all runlists that have at least one run on the plate, newest first."

    @abstractmethod
    def get_submissions(self, tag : str) -> List[PlateSubmissionModel]:
        "Returns the distinct submissions that were measured on the plate via any runlist."

    @abstractmethod
    def get_submission_layout(self, tag : str) -> PlateSubmissionsLayoutModel:
        "Returns the full well grid of the plate with the well -> submission mapping and the submission legend."

    @abstractmethod
    def check_positions(self, tag : str, positions : List[List[bool]]) -> None:
        """Checks that a well selection fits the plate and that the selected wells are free.

        Raises
        ------
        ValueError
            If the plate does not exist, the selection does not match or wells are occupied.
        """

    @abstractmethod
    def delete(self, tag : str) -> bool:
        """Deletes a plate.

        Raises
        ------
        ValueError
            If runs are still stored on the plate.
        """