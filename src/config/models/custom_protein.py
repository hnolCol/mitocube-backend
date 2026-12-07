from pydantic import BaseModel, field_validator
from typing import Optional
import re

class CustomProteinInsertModel(BaseModel):
    """Model for manually (custom) inserted protein entries, e.g. artificial antibodies.
    These entries are added to custom proteomes (e.g. the control proteome) and are 
    not retrieved from Uniprot."""
    tag : str
    gene_name : str
    protein_name : str
    sequence : Optional[str] = None

    @field_validator("tag")
    @classmethod
    def validate_tag(cls, value : str) -> str:
        value = value.strip()
        if len(value) < 2:
            raise ValueError("The protein tag must have at least 2 characters.")
        if not re.match(r"^[A-Za-z0-9_.\-]+$", value):
            raise ValueError("The protein tag may only contain letters, numbers and the characters _ . -")
        return value
    
    @field_validator("gene_name", "protein_name")
    @classmethod
    def validate_names(cls, value : str) -> str:
        value = value.strip()
        if len(value) < 2:
            raise ValueError("Gene and protein names must have at least 2 characters.")
        return value
    
    @field_validator("sequence")
    @classmethod
    def validate_sequence(cls, value : Optional[str]) -> Optional[str]:
        if value is None:
            return None
        value = value.replace(" ", "").replace("\n", "").replace("\r", "").strip().upper()
        if len(value) == 0:
            return None
        if not re.match(r"^[A-Z]+$", value):
            raise ValueError("The sequence may only contain amino acid single letter codes (A-Z).")
        return value
