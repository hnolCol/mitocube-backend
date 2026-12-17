import re

from fastapi import HTTPException

from lib.database.abstract.States import STATE_KINDS

HEX_COLOR_PATTERN = re.compile(r"^#[0-9a-fA-F]{6}$")


def coerce_state_tag(state_tag) -> int:
    """Coerces a state tag to an integer. Accepts ints and numeric strings
    (e.g. tags that were stored or cached as strings) and raises a 400 error
    for anything that is not a valid integer state tag."""
    try:
        return int(str(state_tag).strip())
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail=f"Invalid state tag: {state_tag}")


def validate_state_kind(kind: str) -> str:
    if kind not in STATE_KINDS:
        raise HTTPException(status_code=400, detail=f"Unknown state kind: {kind}")
    return kind


def normalize_state_name(name: str) -> str:
    """Normalizes a state name to the enum-like convention (upper case,
    underscores). Raises a 400 error for empty names."""
    if not isinstance(name, str):
        raise HTTPException(status_code=400, detail="The state name must be a string.")
    normalized = re.sub(r"\s+", "_", name.strip()).upper()
    if len(normalized) == 0:
        raise HTTPException(status_code=400, detail="The state name must not be empty.")
    return normalized


def validate_state_color(color: str) -> str:
    if not isinstance(color, str) or not HEX_COLOR_PATTERN.match(color.strip()):
        raise HTTPException(status_code=400, detail=f"Invalid hex color: {color}")
    return color.strip()
