from pydantic import BaseModel
from typing import Dict, List

class DistResponseModel(BaseModel):
    min : float
    q1 : float
    median : float
    q3 : float
    max : float
    mean : float
    std : float
    count : int
    
    
    
class GroupedCountResponseModel(BaseModel):
    group : str
    year : int
    value : int

class YearQuantileResponseModel(BaseModel):
    year : int
    min : float
    q25 : float
    median : float
    q75 : float
    max : float
    N : int

class HeartbeatEventModel(BaseModel):
    state_tag : int
    since : float

class HeartbeatSubmissionModel(BaseModel):
    submission_tag : str
    created_at : float
    user_tag : str = None
    sample_count : int
    history : List[HeartbeatEventModel]

class HeartbeatCumulativeModel(BaseModel):
    date : str
    counts : Dict[str, int]

class HeartbeatResponseModel(BaseModel):
    total_submissions : int
    generated_at : float
    submissions : List[HeartbeatSubmissionModel]
    cumulative : List[HeartbeatCumulativeModel]
