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


@router.get("/submissions/{submission_tag}/processing_state_transitions", summary="Returns the processing state transitions of all samples of a submission.")
def get_submission_processing_state_transitions(submission_tag: str, user: UserModel = Depends(get_user_from_token), db: DatabaseABC = Depends(get_db)) -> List[Dict]:
    """Returns the processing state transitions of all samples of a submission, e.g. to
    analyze in which state the samples arrived at the facility and how long they remained
    in each state. For every sample the consecutive state pairs are returned; the first
    transition of a sample (arrival at the facility) has from_state_tag = None and the
    last transition has to_state_tag = None while the sample is in the state."""
    check_submission_access(submission_tag=submission_tag, user=user, db=db)
    return db.sample_processing_states.get_state_transitions(submission_tag=submission_tag)


@router.get("/processing_state_heartbeat", summary="Returns the sample processing state heartbeat data. Requires curator rights.")
def get_sample_processing_state_heartbeat(days: int = 180, user: UserModel = Depends(is_user_at_least_curator), db: DatabaseABC = Depends(get_db)) -> Dict:
    """Returns the data for the sample processing state heartbeat view, mirroring the
    submission heartbeat: the full processing state history of every sample (to draw
    the per-sample state trajectories), the total number of samples and the cumulative
    number of samples per day in each processing state over the last `days` days
    ending today. This endpoint is restricted to curators."""
    from datetime import datetime, timedelta, timezone
    days = min(max(days, 1), 3650)
    samples = db.sample_processing_states.get_heartbeat()
    heartbeat_states = [int(state) for state in SampleProcessingStatesEnums]
    generated_at = datetime.now(timezone.utc).timestamp() * 1000
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    cumulative = []
    for day_offset in range(days, -1, -1):
        day = today - timedelta(days=day_offset)
        day_end_ms = (day.timestamp() + 86400 - 1) * 1000
        counts = {str(state): 0 for state in heartbeat_states}
        for sample in samples:
            state_at_day = None
            for event in sample["history"]:
                if event["since"] <= day_end_ms:
                    state_at_day = event["state_tag"]
                else:
                    break
            if state_at_day is None:
                continue
            if str(state_at_day) in counts:
                counts[str(state_at_day)] += 1
        cumulative.append({"date": day.strftime("%Y-%m-%d"), "counts": counts})
    return {"total_samples": len(samples),
            "generated_at": generated_at,
            "samples": samples,
            "cumulative": cumulative}
