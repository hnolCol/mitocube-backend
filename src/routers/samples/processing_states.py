from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from lib.database.Database import get_db
from lib.database.abstract.Database import DatabaseABC
from typing import Dict, List

from config.enums.sample_states import SampleProcessingStatesEnums, SampleProcessingStateColors
from config.models.user import UserModel

from services.users import get_user_from_token, is_user_at_least_curator
from services.submission import check_submission_access


router = APIRouter(dependencies=[Depends(get_user_from_token)],
    prefix="/api/samples",
    tags=["Samples"],
    )


class BulkSampleProcessingStateModel(BaseModel):
    """Bulk update of the processing state of a list of samples, e.g. all
    selected samples of a submission or a whole plate."""
    sample_tags: List[str]
    state: SampleProcessingStatesEnums


@router.get("/processing_states", summary="Returns the sample processing states enum as well as the colors associated with the states.")
def get_processing_states(user: UserModel = Depends(get_user_from_token)) -> Dict:
    return {state.name: {"tag": int(state.value), "color": SampleProcessingStateColors[state.name].value}
            for state in SampleProcessingStatesEnums}


@router.get("/{sample_tag}/processing_state", response_model=int, summary="Returns the current processing state of a sample.")
def get_sample_processing_state(sample_tag: str, user: UserModel = Depends(get_user_from_token), db: DatabaseABC = Depends(get_db)) -> int:
    if not db.samples.exists(tag=sample_tag):
        raise HTTPException(status_code=404, detail=f"No sample found for tag {sample_tag}")
    state = db.sample_processing_states.get_state(sample_tag=sample_tag)
    if state is None:
        raise HTTPException(status_code=404, detail="The sample has no processing state yet.")
    return int(state)


@router.get("/{sample_tag}/processing_state/history", summary="Returns the complete processing state history of a sample.")
def get_sample_processing_state_history(sample_tag: str, user: UserModel = Depends(get_user_from_token), db: DatabaseABC = Depends(get_db)) -> List[Dict]:
    if not db.samples.exists(tag=sample_tag):
        raise HTTPException(status_code=404, detail=f"No sample found for tag {sample_tag}")
    return db.sample_processing_states.get_state_history(sample_tag=sample_tag)


@router.patch("/processing_state", response_model=List[str], summary="Bulk sets the processing state of a list of samples. Requires curator rights.")
def set_sample_processing_state(update: BulkSampleProcessingStateModel, user: UserModel = Depends(is_user_at_least_curator), db: DatabaseABC = Depends(get_db)) -> List[str]:
    """Bulk sets the processing state for a list of samples. Any state can be set at
    any time (including setting a sample back for a re-digest). Only curators and
    admins may set sample processing states. Returns the tags of the samples that
    were updated."""
    updated_sample_tags = db.sample_processing_states.set_state(sample_tags=update.sample_tags,
                                                                state=update.state,
                                                                user_tag=user.tag)
    if len(updated_sample_tags) == 0:
        raise HTTPException(status_code=404, detail="None of the samples was found.")
    return updated_sample_tags


@router.get("/submissions/{submission_tag}/processing_states", summary="Returns the current processing state of each sample of a submission.")
def get_submission_sample_processing_states(submission_tag: str, user: UserModel = Depends(get_user_from_token), db: DatabaseABC = Depends(get_db)) -> List[Dict]:
    check_submission_access(submission_tag=submission_tag, user=user, db=db)
    samples = db.submissions.get_samples(tag=submission_tag)
    states = {}
    for sample_tag in samples:
        state = db.sample_processing_states.get_state(sample_tag=sample_tag)
        states[sample_tag] = None if state is None else int(state)
    return [{"sample_tag": sample_tag, "state_tag": state} for sample_tag, state in states.items()]


@router.get("/submissions/{submission_tag}/processing_state_counts", summary="Returns the number of samples of a submission per current processing state.")
def get_submission_processing_state_counts(submission_tag: str, user: UserModel = Depends(get_user_from_token), db: DatabaseABC = Depends(get_db)) -> Dict[int, int]:
    check_submission_access(submission_tag=submission_tag, user=user, db=db)
    return db.sample_processing_states.get_state_counts(submission_tag=submission_tag)
