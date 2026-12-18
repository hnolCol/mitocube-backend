from pydantic import BaseModel, model_validator
from typing import List, Dict, Optional

from config.models.precursors import parse_modification_strings, validate_modification_sites, derive_precursor_tag

class ProteinGroupQuantificationModel(BaseModel):
    tag : str # Protein group tag
    sample_tag : str # Sample tag
    value : float  # Quantification value (intensity, such as LFQ, iBAQ, TMT, etc)

class ProteinQuantificationBulkInsertModel(BaseModel):
    quantifications: List[ProteinGroupQuantificationModel]

class PrecursorQuantificationModel(BaseModel):
    tag : Optional[str] = None # Precursor tag; derived from sequence, charge and modifications when not provided
    sample_tag : str # Sample tag
    value : float # Quantification value (log2 intensity of the precursor)
    score : Optional[float] = 0.0  # Score of the precursor identification (e.g. DIA-NN or Spectronaut score)
    rt : Optional[float] = None # Retention time of the precursor
    im : Optional[float] = None # Ion mobility of the precursor (e.g. from timsTOF instruments, not all data contains ion mobility)
    charge : Optional[int] = None # Charge state of the precursor (from the upload file)
    protein_group_tag : Optional[str] = None # Protein group the precursor maps to; used to create the HAS_PRECURSOR link
    sequence : Optional[str] = None # Peptide sequence; required when modifications are given
    modifications : List[str] = [] # Modification strings 'residue+position:unimod_id' (e.g. ['S4:21']), referencing Modification nodes (:Modification:Trait) by UniMod id

    @model_validator(mode="after")
    def derive_and_check_tag(self):
        if not self.modifications:
            if self.tag is None:
                raise ValueError("The precursor tag is required for unmodified precursors.")
            return self
        if self.sequence is None or self.charge is None:
            raise ValueError("Modified precursor rows require the sequence and the charge state so the tag can be derived.")
        sites = parse_modification_strings(self.modifications)
        validate_modification_sites(self.sequence, sites)
        self.modifications = [site.to_string() for site in sites]
        derived_tag = derive_precursor_tag(self.sequence, self.charge, sites)
        if self.tag is not None and self.tag != derived_tag:
            raise ValueError(f"The tag {self.tag} does not match the derived tag {derived_tag} (sequence, charge, modifications).")
        self.tag = derived_tag
        return self

class PrecursorQuantificationBulkInsertModel(BaseModel):
    quantifications: List[PrecursorQuantificationModel]
