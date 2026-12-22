from pydantic import BaseModel, field_validator, model_validator
from typing import Optional, List


class PTMSiteBaseModel(BaseModel):
    """
    A post translational modification site. The tag is derived from the protein tag,
    the position and the modification, e.g. P12345_S473_PHOSPHO. If no protein tag is
    given (group level identification where the position is ambiguous across the
    proteins of the group), the tag is derived from the protein group tag instead,
    e.g. pg12345_S473_PHOSPHO.
    A PTM site is supported by one or multiple modified precursors (the evidence) and is
    quantified per sample via a [:QUANTIFIED] relationship.
    """
    tag : Optional[str] = None
    protein_group_tag : str
    protein_tag : Optional[str] = None
    position : int
    modification : str
    unimod_id : Optional[int] = None # links the site to its Modification entity (:Modification:Trait); when given, the site is connected via [:OF_MODIFICATION] and becomes available to the precursor-based site collapse
    residue : Optional[str] = None
    sequence_window : Optional[str] = None #the sequence window around the modification, e.g. the flanking residues; although derivable from the protein sequence it is stored since it is what the search engine localized against
    precursor_tags : List[str] = []

    @model_validator(mode="after")
    def derive_tag(self):
        """
        Derives the tag from the protein tag (or the protein group tag if no protein tag
        is given), the position and the modification. If a tag is provided it must match
        the derived tag, otherwise a ValueError is raised to prevent tags that lie about
        what they identify.
        """
        base_tag = self.protein_tag if self.protein_tag is not None else self.protein_group_tag
        derived_tag = f"{base_tag}_{self.position}_{self.modification}"
        if self.tag is not None and self.tag != derived_tag:
            raise ValueError(f"The tag {self.tag} does not match the derived tag {derived_tag} (protein/group tag, position, modification).")
        self.tag = derived_tag
        return self


class PTMSiteInsertModel(PTMSiteBaseModel):
    """
    Model for inserting a PTM site. The tag is derived and validated from the protein
    tag (or protein group tag), the position and the modification. The site is linked
    to the given protein group via [:OF_PROTEIN_GROUP] and to the supporting precursors
    via [:SUPPORTED_BY].
    value is the log2 intensity of the site quantification, score the identification
    score and site_localization the localization probability (e.g. from DIA-NN or
    Spectronaut) of the modification within the site.
    """
    value : Optional[float] = None
    score : Optional[float] = None
    site_localization : Optional[float] = None


class PTMSiteResponseModel(PTMSiteBaseModel):
    """
    Model for returning a PTM site.
    """
    quantified : bool = False
    unimod_id : Optional[int] = None
    precursor_count : int = 0 # number of distinct supporting precursors ([:SUPPORTED_BY])
    precursor_tags : List[str] = []


class PTMSiteTextsRequestModel(BaseModel):
    """Request model for resolving display texts of PTM site tags in bulk. Accepts single
    site tags (e.g. P12345_S473_PHOSPHO) and multi-site feature tags (e.g. P12345_473+489_PHOSPHO)."""
    tags : List[str]

class PTMSiteTextModel(BaseModel):
    """Display text resolution for a PTM site tag or multi-site feature tag. The text follows
    the 'GeneName residue+position modification' scheme, e.g. 'AKT1 S473 PHOSPHO' for a single
    site or 'AKT1 S473+S489 PHOSPHO' for a multi-site feature. Unknown tags resolve to themselves."""
    tag : str
    kind : str # 'site', 'multi_site' or 'unknown'
    text : str
    gene_name : Optional[str] = None
    protein_group_tag : Optional[str] = None
    position : Optional[int] = None # single sites only
    positions : List[int] = [] # multi-site features: the combined positions
    residue : Optional[str] = None
    modification : Optional[str] = None
    unimod_id : Optional[int] = None


def build_multi_site_feature_tag(protein_tag : str, positions : List[int], modification : str) -> str:
    """
    Builds the tag of a multi-site feature from its constituent sites, e.g.
    P12345_S473+S489_PHOSPHO. The feature is the quantitative home of the precursors that
    carry the modification at multiple positions of the same protein at once (e.g. a doubly
    phosphorylated precursor); it maps to each of its constituent sites.
    """
    joined_positions = "+".join(str(position) for position in sorted(positions))
    return f"{protein_tag}_{joined_positions}_{modification}"
