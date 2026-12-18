from abc import ABC, abstractmethod
from typing import List, Optional

from config.models.modifications import ModificationInsertModel, ModificationResponseModel, ModificationBaseModel


class ModificationsABC(ABC):
    """Manages the UniMod modifications, stored as dual-label (:Modification:Trait)
    nodes so that they participate in the regular attribute/trait machinery while
    carrying UniMod specific fields (unimod_id, mass_shift, amino_acids) directly
    on the node."""

    @abstractmethod
    def insert(self, modification: ModificationInsertModel) -> bool:
        """Inserts a modification trait. Raises ValueError if the parent attribute does not exist
        or the UniMod id is already used by another modification."""

    def _utils_insert_from_file(self, file_path: str):
        """Inserts the modifications from a seed file (JSON with the keys 'attribute_tag' and
        'modifications'). Idempotent: existing modifications are merged, admin edits are kept."""
        raise NotImplementedError

    def seed_defaults_if_missing(self, file_path: str) -> dict:
        """Seeds the default modifications from the seed file if no modifications exist yet,
        creating the parent attribute (gated by the att_ptm_enrichment traits) if needed, so
        existing databases are expanded automatically on startup. Does nothing if any
        modification is already present."""
        raise NotImplementedError

    @abstractmethod
    def get(self, trait_tag: str) -> Optional[ModificationResponseModel]:
        """Returns the modification trait with the given tag or None if it does not exist."""

    @abstractmethod
    def get_all(self, attribute_tag: Optional[str] = None, include_hidden: bool = True, limit: Optional[int] = None) -> List[ModificationResponseModel]:
        """Returns all modifications, optionally filtered by the parent attribute tag."""

    @abstractmethod
    def find(self, search_string: str, attribute_tag: Optional[str] = None, limit: int = 50) -> List[str]:
        """Returns the tags of the modifications whose lowercase search string s matches the (tokenized) search string."""

    @abstractmethod
    def exists(self, trait_tag: str) -> bool:
        """Returns True if a modification trait with the given tag exists."""

    @abstractmethod
    def count(self, attribute_tag: Optional[str] = None) -> int:
        """Returns the number of stored modifications, optionally restricted to one attribute."""

    @abstractmethod
    def update(self, trait_tag: str, modification: ModificationBaseModel) -> bool:
        """Updates a modification's mutable properties (text, description, priority, unimod_id, mass_shift, amino_acids, hidden)."""

    @abstractmethod
    def delete(self, trait_tag: str) -> bool:
        """Deletes a modification if it is not referenced by any condition application via [:INSTANCE_OF].
        Raises ValueError if the modification is still in use or does not exist."""
