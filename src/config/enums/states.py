from enum import IntEnum, Enum

class SubmissionStatesEnums(IntEnum):
    """
    Enumerate of the submission states.
    The state tags are spaced by 10 so that intermediate states
    (e.g. MEASURING_PAUSED between MEASURING and ANALYSIS) can be
    added without breaking the order of the existing states.
    """
    CANCELED = -20
    AWAITING_SAMPLES = -10
    SUBMITTED = 0
    PROCESSED = 10
    MEASURING = 20
    MEASURING_PAUSED = 25
    ANALYSIS = 30
    DONE = 40
    ACTIVE = 50
    PUBLISHED = 60

class SubmissionStateColors(Enum):
    CANCELED = "#1e3f49"
    AWAITING_SAMPLES = "#484848"
    SUBMITTED = "#cfcfcf"
    PROCESSED = "#93b98e"
    MEASURING = "#558ba4"
    MEASURING_PAUSED = "#7d7d7d"
    ANALYSIS = "#dbae57"
    DONE = "#eb6a47"
    ACTIVE = "#ac3e30"
    PUBLISHED = "#8e24aa"


def coerce_state_tag(state_tag):
    """Coerces a submission state tag to the current state scale (tags spaced by 10).
    Accepts tags of the current scale directly and tags of the old scale (CANCELED=-2
    ... PUBLISHED=6) by multiplying them by 10, so that values stored or cached before
    the state scale migration keep working (e.g. attribute min states returned from the
    database or held in the frontend caches).
    Raises a ValueError for values that are valid on neither scale."""
    try:
        return SubmissionStatesEnums(int(state_tag))
    except ValueError:
        pass
    try:
        return SubmissionStatesEnums(int(state_tag) * 10)
    except ValueError:
        raise ValueError(f"Unknown submission state tag: {state_tag}")
