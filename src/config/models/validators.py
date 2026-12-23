from typing import List


def normalize_search_string(v: List[str] | str | None) -> str:
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    return " ".join([str(s).lower() for s in v if s is not None])


def validate_unimod_id(v: int) -> int:
    if v <= 0:
        raise ValueError("The UniMod id must be a positive integer, e.g. 21 for Phosphorylation.")
    return int(v)
