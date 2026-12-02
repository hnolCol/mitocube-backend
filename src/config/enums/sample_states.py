from enum import IntEnum, Enum

class SampleProcessingStatesEnums(IntEnum):
    """
    Enumerate of the sample processing states. They track the wet-lab
    processing of a sample between the submission states SUBMITTED and
    PROCESSED. The state tags are spaced by 10 so that intermediate
    states can be added without breaking the order of the existing
    states. There is no enforced entry point or order: samples can also
    arrive at a later state (e.g. already cleaned up) and states can be
    set again at any time (e.g. a re-digest sets the sample back to
    DIGESTED). ON_EVOTIP and CLEANED_UP are two equal terminal endpoints:
    the samples are ready for LC-MS, either stored on Evotips or as a
    cleaned up liquid solution.
    """
    PRE_LYSIS = 10
    LYSED = 20
    CONCENTRATION_MEASURED = 30
    CONCENTRATION_NORMALIZED = 40
    DIGESTED = 50
    PTM_ENRICHED = 55
    CLEANED_UP = 60
    ON_EVOTIP = 65

class SampleProcessingStateColors(Enum):
    PRE_LYSIS = "#cfcfcf"
    LYSED = "#b5cda1"
    CONCENTRATION_MEASURED = "#93b98e"
    CONCENTRATION_NORMALIZED = "#6fa287"
    DIGESTED = "#dbae57"
    PTM_ENRICHED = "#7e57c2"
    CLEANED_UP = "#43a047"
    ON_EVOTIP = "#0288d1"
