from pydantic import BaseModel, field_validator, model_validator
from typing import Any, Optional, List


class ModificationBaseModel(BaseModel):
    """
    BaseModel for a UniMod modification trait.

    A modification is stored as a node carrying both labels (:Modification:Trait) so that it
    participates in the regular attribute/trait machinery (e.g. as a child trait of
    att_experiment_type -> PTM Enrichment) while remaining queryable as :Modification alone.
    The UniMod specific fields (unimod_id, mass_shift, amino_acids) are properties directly
    on the node.

    Parameters
    ----------
    attribute_tag : str
        Tag of the attribute the modification is a trait of, e.g. 'att_peptide_modification'.
    value : str
        The trait value, e.g. 'phosphorylation'. Must not contain ':' since the tag is derived
        as '{attribute_tag}:{value}'.
    text : str
        Display name of the modification, e.g. 'Phosphorylation'.
    description : str, optional, default ""
        Description of the modification.
    priority : int, optional, default 500
        Display priority of the trait.
    unimod_id : int
        The UniMod accession number, e.g. 21 for Phosphorylation.
    prefix : str, optional
        Short display prefix of the modification used in site notations, e.g. 'p' for
        Phospho (pS473), 'o' for Oxidation (oM35), 'ac' for Acetyl (acK10). Optional;
        when absent, site texts fall back to the full modification name.
    mass_shift : float
        Monoisotopic mass shift of the modification in dalton, e.g. 79.966331.
    amino_acids : List[str]
        One-letter amino acid codes the modification can target, e.g. ['S', 'T', 'Y'].
        May be empty for terminus-specific modifications.
    hidden : bool, optional, default False
        If True, the modification trait is only selectable where the parent attribute gates
        it (e.g. after selecting PTM Enrichment) and is excluded from generic trait listings.
    s : str
        The lowercase search string the trait is matched against in trait queries, e.g.
        'phosphorylation unimod:21 s t y'.
    """
    attribute_tag: str
    value: str
    text: str
    description: Optional[str] = ""
    priority: int = 500
    unimod_id: int
    prefix: Optional[str] = None
    mass_shift: float
    amino_acids: List[str] = []
    hidden: bool = False
    s: Optional[str] = None

    @field_validator("prefix")
    @classmethod
    def check_prefix(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        v = str(v).strip().lower()
        if not v or not v.isalnum():
            raise ValueError(f"The modification prefix must be a short alphanumeric code, e.g. 'p' for Phospho, got '{v}'.")
        return v

    @field_validator("s", mode="before")
    @classmethod
    def check_search(cls, v: Any) -> str:
        """Lowercases the search string. Accepts a string or a list of strings which are joined."""
        if v is None:
            return ""
        if isinstance(v, str):
            return v.lower()
        return " ".join([str(s).lower() for s in v if s is not None])

    @field_validator("attribute_tag")
    @classmethod
    def check_attribute_tag(cls, v: str) -> str:
        if not v.startswith("att_"):
            raise ValueError("Attribute Tags must start with 'att_'. Example : 'att_peptide_modification'")
        return str(v)

    @field_validator("value")
    @classmethod
    def check_value(cls, v: str) -> str:
        v = str(v).strip().lower()
        if not v:
            raise ValueError("The modification value must not be empty.")
        if ":" in v:
            raise ValueError("The modification value must not contain ':' since the tag is derived as '{attribute_tag}:{value}'.")
        return v

    @field_validator("unimod_id")
    @classmethod
    def check_unimod_id(cls, v: int) -> int:
        if v <= 0:
            raise ValueError("The UniMod id must be a positive integer, e.g. 21 for Phosphorylation.")
        return int(v)

    @field_validator("mass_shift")
    @classmethod
    def check_mass_shift(cls, v: float) -> float:
        v = float(v)
        if v == 0.0:
            raise ValueError("The mass shift of a modification must not be zero.")
        return v

    @field_validator("amino_acids", mode="before")
    @classmethod
    def check_amino_acids(cls, v: List[str]) -> List[str]:
        if v is None:
            return []
        if not isinstance(v, list):
            v = [v]
        checked = []
        for aa in v:
            aa = str(aa).strip().upper()
            if len(aa) != 1 or not aa.isalpha():
                raise ValueError(f"Amino acids must be single one-letter codes, got '{aa}'.")
            checked.append(aa)
        return checked


class ModificationInsertModel(ModificationBaseModel):
    """
    Model for inserting a new modification trait. The tag is generated from
    attribute_tag and value as '{attribute_tag}:{value}'. If no search string is
    given, s is generated lowercase from the text, description, UniMod id and
    amino acids.
    """
    tag: Optional[str] = None

    @model_validator(mode="after")
    def generate_tag(self):
        self.tag = f"{self.attribute_tag}:{self.value}"
        if not self.s:
            self.s = " ".join(filter(None, [
                self.text,
                self.description,
                f"unimod:{self.unimod_id}",
                self.prefix,
                " ".join(self.amino_acids),
            ])).lower()
        return self


class ModificationResponseModel(ModificationBaseModel):
    """
    Model for returning a modification trait.
    """
    tag: str
