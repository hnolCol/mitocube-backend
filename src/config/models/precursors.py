import re
from pydantic import BaseModel, field_validator, model_validator
from typing import Optional, List

MODIFICATION_STRING_PATTERN = re.compile(r"^([A-Za-z])(\d+):(\d+)$")


class PrecursorModificationSiteModel(BaseModel):
    """A single modification site of a precursor, e.g. the phosphorylation (UniMod 21) of
    the threonine at position 4 of the peptide sequence. The site is stored on the
    [:CARRIES] relationship to the Modification node (:Modification:Trait)."""
    residue: str
    position: int
    unimod_id: int

    @field_validator("residue")
    @classmethod
    def check_residue(cls, v: str) -> str:
        v = str(v).strip().upper()
        if len(v) != 1 or not v.isalpha():
            raise ValueError(f"The modification residue must be a single one-letter code, got '{v}'.")
        return v

    @field_validator("position")
    @classmethod
    def check_position(cls, v: int) -> int:
        if v < 1:
            raise ValueError("The modification position must be a 1-based position within the sequence (>= 1).")
        return int(v)

    @field_validator("unimod_id")
    @classmethod
    def check_unimod_id(cls, v: int) -> int:
        if v <= 0:
            raise ValueError("The UniMod id must be a positive integer, e.g. 21 for Phosphorylation.")
        return int(v)

    @classmethod
    def from_string(cls, modification_string: str) -> "PrecursorModificationSiteModel":
        """Parses a modification string of the form 'residue+position:unimod_id',
        e.g. 'S4:21' for the phosphorylation (UniMod 21) of serine 4."""
        match = MODIFICATION_STRING_PATTERN.match(str(modification_string).strip())
        if not match:
            raise ValueError(
                f"The modification string '{modification_string}' is invalid. "
                "Expected the form 'residue+position:unimod_id', e.g. 'S4:21'."
            )
        residue, position, unimod_id = match.groups()
        return cls(residue=residue, position=int(position), unimod_id=int(unimod_id))

    def to_string(self) -> str:
        return f"{self.residue}{self.position}:{self.unimod_id}"


def parse_modification_strings(modification_strings: List[str]) -> List[PrecursorModificationSiteModel]:
    """Parses a list of modification strings, e.g. ['S4:21', 'T8:21'], into modification
    site models. Raises ValueError for invalid strings. Duplicate sites are removed."""
    if modification_strings is None:
        return []
    sites = []
    seen = set()
    for modification_string in modification_strings:
        site = PrecursorModificationSiteModel.from_string(modification_string)
        key = site.to_string()
        if key not in seen:
            seen.add(key)
            sites.append(site)
    return sites


def validate_modification_sites(sequence: str, sites: List[PrecursorModificationSiteModel]) -> None:
    """Validates that every site's position lies within the sequence and that the residue
    matches the sequence at the position."""
    for site in sites:
        if site.position > len(sequence):
            raise ValueError(
                f"The modification position {site.position} lies outside the sequence "
                f"'{sequence}' of length {len(sequence)}."
            )
        if sequence[site.position - 1].upper() != site.residue:
            raise ValueError(
                f"The modification residue {site.residue} does not match the sequence "
                f"residue {sequence[site.position - 1]} at position {site.position}."
            )


def derive_precursor_tag(sequence: str, charge: int, sites: Optional[List[PrecursorModificationSiteModel]] = None) -> str:
    """Derives the precursor tag from the sequence, the charge state and the modification sites.
    The tag of an unmodified precursor is '{sequence}.{charge}', e.g. 'PEPTIDEK.2'. A modified
    precursor additionally carries its modification sites sorted by (position, unimod id) as
    '_residue+position:unimod_id' suffixes, e.g. 'PEPTIDEK.2_T4:21_S8:21'. This makes the tag
    unique per chemical species: two precursors with the same sequence and charge but different
    modifications have different m/z and different tags."""
    sequence = str(sequence).strip().upper()
    tag = f"{sequence}.{charge}"
    if not sites:
        return tag
    for site in sorted(sites, key=lambda s: (s.position, s.unimod_id)):
        tag += f"_{site.to_string()}"
    return tag


class PrecursorBaseModel(BaseModel):
    """Base model for precursors. The tag of an unmodified precursor is the sequence followed
    by the charge state, e.g. PEPTIDEK.2. The tag of a modified precursor additionally carries
    its modification sites, e.g. PEPTIDEK.2_T4:21."""
    tag: str
    sequence: str
    charge: int

    @field_validator("sequence")
    @classmethod
    def check_sequence(cls, v: str) -> str:
        return str(v).strip().upper()


class PrecursorResponseModel(PrecursorBaseModel):
    """Model for precursors."""
    mz: Optional[float] = None
    im: Optional[float] = None
    protein_group_tag: Optional[str] = None
    protein_group_tags: Optional[List[str]] = None
    modifications: List[str] = []  # modification strings 'residue+position:unimod_id', from the [:CARRIES] relationships
    quantified: bool = False


class PrecursorInsertModel(PrecursorBaseModel):
    """Model for inserting precursors. The precursor is connected to one or multiple protein groups.
    mz is the mass-to-charge ratio of the precursor and im the optional ion mobility value
    (e.g. from timsTOF instruments, not all data contains ion mobility). value is the
    log2 intensity of the precursor quantification. score is the identification score of the precursor
    (e.g. DIA-NN or Spectronaut score).
    The retention time is not stored on the precursor node since it is setup specific
    (column, gradient) and therefore has no ground truth. It is only stored on the
    [:QUANTIFIED] relationship per acquisition.
    modifications is a list of modification strings 'residue+position:unimod_id'
    (e.g. ['S4:21']), each referencing a Modification node (:Modification:Trait) by its
    UniMod id. The tag is derived from the sequence, the charge state and the modification
    sites; a provided tag must match the derived tag."""
    mz: Optional[float] = None
    im: Optional[float] = None
    value: Optional[float] = None  # log2 intensity of the precursor quantification
    score: Optional[float] = None
    protein_group_tags: List[str]
    modifications: List[str] = []

    @model_validator(mode="after")
    def derive_and_check_tag(self):
        sites = parse_modification_strings(self.modifications)
        validate_modification_sites(self.sequence, sites)
        self.modifications = [site.to_string() for site in sites]
        derived_tag = derive_precursor_tag(self.sequence, self.charge, sites)
        if self.tag != derived_tag:
            raise ValueError(f"The tag {self.tag} does not match the derived tag {derived_tag} (sequence, charge, modifications).")
        return self
