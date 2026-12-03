from pydantic import BaseModel, Field, field_validator
from typing import List, Optional
import re

AMINO_ACID_PATTERN = re.compile(r"^[ACDEFGHIKLMNPQRSTVWY]+$")


def normalize_sequence(sequence: str) -> str:
    """Removes all whitespace and converts the sequence to upper case."""
    return re.sub(r"\s+", "", sequence).upper()


class SubmissionSequenceModel(BaseModel):
    """A sequence (e.g. a transgene without a UniProt entry) attached to a submission.
    The sequence must contain amino acid characters only."""
    name: Optional[str] = None
    sequence: str = Field(..., min_length=5)

    @field_validator("sequence", mode="after")
    @classmethod
    def validate_amino_acids(cls, v: str) -> str:
        normalized = normalize_sequence(v)
        if not AMINO_ACID_PATTERN.match(normalized):
            raise ValueError("The sequence must consist of amino acid characters only.")
        return normalized


class SubmissionSequenceResponseModel(BaseModel):
    tag: str
    name: Optional[str] = None
    sequence: str
    length: int
