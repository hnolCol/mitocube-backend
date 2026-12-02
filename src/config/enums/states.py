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
    PUBLISHED = "#43a047"
