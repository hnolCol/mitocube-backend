from typing import Optional

from pydantic import BaseModel, field_validator

from services.states import coerce_state_tag, normalize_state_name, validate_state_color


class StateInsertModel(BaseModel):
    """A new state definition. The tag is immutable once created: it can be
    chosen on creation (it determines the display order of the states) or is
    allocated by the backend if left empty."""
    tag: Optional[int] = None
    name: str
    color: str

    @field_validator("tag")
    @classmethod
    def validate_tag(cls, value: Optional[int]) -> Optional[int]:
        if value is None:
            return value
        return coerce_state_tag(value)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return normalize_state_name(value)

    @field_validator("color")
    @classmethod
    def validate_color(cls, value: str) -> str:
        return validate_state_color(value)


class StateUpdateModel(BaseModel):
    """Updates the name and/or color of an existing state. The state tag
    itself is immutable."""
    name: Optional[str] = None
    color: Optional[str] = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        return normalize_state_name(value)

    @field_validator("color")
    @classmethod
    def validate_color(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return value
        return validate_state_color(value)
