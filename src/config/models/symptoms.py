from pydantic import BaseModel, field_validator
from typing import Optional, List
from config.models.validators import normalize_search_string

class SymptomModel(BaseModel):
    
    tag : str 
    text : str 
    description : str 
    priority : int 
    s : Optional[str] = None
    
    @field_validator('s', mode="before")
    def check_search(cls, v : List[str]|str, field):
        return normalize_search_string(v)
    


class SymptomInsertModel(BaseModel):
    text: str
    description: str
    priority: int

class SymptomResponseModel(BaseModel):
    tag : str 
    text : str 
    description : str 
    priority : int 