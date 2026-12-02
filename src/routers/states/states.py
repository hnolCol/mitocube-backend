from fastapi import APIRouter, Depends, BackgroundTasks, HTTPException, Query
from config.enums.states import SubmissionStatesEnums, SubmissionStateColors
from config.enums.sample_states import SampleProcessingStatesEnums, SampleProcessingStateColors


from services.users import get_user_from_token





router = APIRouter(dependencies=[Depends(get_user_from_token)],
    prefix="/api/states",
    tags=["States"],
    )


@router.get('/samples/{state_tag}/name')
def get_sample_state_name(state_tag : int) -> str:
    """Returns the name of the sample processing state for the given state tag."""
    try:
        return SampleProcessingStatesEnums(state_tag).name
    except:
        raise HTTPException(status_code=400, detail="The sample processing state was not found.")

@router.get('/samples/{state_tag}/color')
def get_sample_state_color(state_tag : int) -> str:
    """Returns the color of the sample processing state for the given state tag."""
    try:
        state_name = SampleProcessingStatesEnums(state_tag).name
        return SampleProcessingStateColors[state_name].value
    except:
        raise HTTPException(status_code=400, detail="The sample processing state was not found or no color is associated to it.")

@router.get('/{state_tag}/name')
def get_state_name(state_tag : int) -> str:
    "" 
    try: 
        return SubmissionStatesEnums(state_tag).name
    except:
        raise HTTPException(status_code=400, detail="The state was not found.")
        
@router.get('/{state_tag}/color')
def get_state_name(state_tag : int) -> str:
    "" 
    try:
        state_name = SubmissionStatesEnums(state_tag).name

        return SubmissionStateColors[state_name].value
    except Exception as e:
        print(e)
        raise HTTPException(status_code=400, detail="The state was not found or no color is associated to it.")
    