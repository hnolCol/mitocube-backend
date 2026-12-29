from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field
from lib.database.Database import get_db
from lib.database.abstract.Database import DatabaseABC
from typing import Dict, List

from config.enums.sample_states import SampleProcessingStatesEnums
from config.settings.general import get_general_settings
from lib.database.abstract.States import PROCESSING_STATES
from services.states import coerce_state_tag
from config.models.user import UserModel

from services.users import get_user_from_token, is_user_at_least_curator
from services.submission import check_submission_access
from services.notifications import notify_subscribers
from config.enums.notifications import NotificationEventsEnum


router = APIRouter(dependencies=[Depends(get_user_from_token)],
    prefix="/api/samples",
    tags=["Samples"],
    )


class BulkSampleProcessingStateModel(BaseModel):
    """Bulk update of the processing state of a list of samples, e.g. all
    selected samples of a submission or a whole plate."""
    sample_tags: List[str]
    state: int


@router.get("/processing_states", summary="Returns the sample processing states enum as well as the colors associated with the states.")
def get_processing_states(user: UserModel = Depends(get_user_from_token), db: DatabaseABC = Depends(get_db)) -> Dict:
    return {state["name"]: {"tag": state["tag"], "color": state["color"]}
            for state in db.states.list_states(kind=PROCESSING_STATES)}


@router.get("/{sample_tag}/processing_state", response_model=int, summary="Returns the current processing state of a sample.")
def get_sample_processing_state(sample_tag: str, user: UserModel = Depends(get_user_from_token), db: DatabaseABC = Depends(get_db)) -> int:
    if not db.samples.exists(tag=sample_tag):
        raise HTTPException(status_code=404, detail=f"No sample found for tag {sample_tag}")
    submission_tag = db.sample_processing_states.get_submission_tag(sample_tag=sample_tag)
    if submission_tag is None:
        raise HTTPException(status_code=404, detail=f"No submission found for sample {sample_tag}")
    check_submission_access(submission_tag=submission_tag, user=user, db=db)
    state = db.sample_processing_states.get_state(sample_tag=sample_tag)
    if state is None:
        raise HTTPException(status_code=404, detail="The sample has no processing state yet.")
    return int(state)


@router.get("/{sample_tag}/processing_state/history", summary="Returns the complete processing state history of a sample.")
def get_sample_processing_state_history(sample_tag: str, user: UserModel = Depends(get_user_from_token), db: DatabaseABC = Depends(get_db)) -> List[Dict]:
    if not db.samples.exists(tag=sample_tag):
        raise HTTPException(status_code=404, detail=f"No sample found for tag {sample_tag}")
    submission_tag = db.sample_processing_states.get_submission_tag(sample_tag=sample_tag)
    if submission_tag is None:
        raise HTTPException(status_code=404, detail=f"No submission found for sample {sample_tag}")
    check_submission_access(submission_tag=submission_tag, user=user, db=db)
    return db.sample_processing_states.get_state_history(sample_tag=sample_tag)


@router.patch("/processing_state", response_model=List[str], summary="Bulk sets the processing state of a list of samples. Requires curator rights.")
def set_sample_processing_state(background_tasks: BackgroundTasks, update: BulkSampleProcessingStateModel, user: UserModel = Depends(is_user_at_least_curator), db: DatabaseABC = Depends(get_db)) -> List[str]:
    """Bulk sets the processing state for a list of samples. Any state can be set at
    any time (including setting a sample back for a re-digest). Only curators and
    admins may set sample processing states. Returns the tags of the samples that
    were updated."""
    state_tag = coerce_state_tag(update.state)
    state = db.states.get_state(kind=PROCESSING_STATES, state_tag=state_tag)
    if state is None:
        raise HTTPException(status_code=404, detail=f"The state {state_tag} was not found.")
    updated_sample_tags = db.sample_processing_states.set_state(sample_tags=update.sample_tags,
                                                                state_tag=state_tag,
                                                                state_text=state["name"],
                                                                user_tag=user.tag)
    if len(updated_sample_tags) == 0:
        raise HTTPException(status_code=404, detail="None of the samples was found.")
    try:
        submission_tag = db.sample_processing_states.get_submission_tag(sample_tag=updated_sample_tags[0])
        submission_title = db.submissions.get_title(tag=submission_tag) if submission_tag else None
    except Exception:
        submission_tag, submission_title = None, None
    notify_subscribers(background_tasks=background_tasks,
                       db=db,
                       event=NotificationEventsEnum.SAMPLE_PROCESSING_STATE_CHANGE,
                       context={"sample_tag": ", ".join(updated_sample_tags),
                                "tag": submission_tag or "",
                                "title": submission_title or "",
                                "state": state["name"],
                                "url": f"{get_general_settings().url}submissions/{submission_tag}" if submission_tag else ""})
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


@router.get("/processing_state_flows", summary="Returns the aggregated processing state flows of all samples. Requires curator rights.")
def get_sample_processing_state_flows(user: UserModel = Depends(is_user_at_least_curator), db: DatabaseABC = Depends(get_db)) -> Dict:
    """Returns the aggregated processing state flows of all samples in the database for
    the facility-wide processing flow diagram (Sankey): for every state transition the
    number of samples that made the transition and the time they remained in the source
    state (median, min and max in days). Transitions starting from None are the arrival
    of the samples at the facility (their first recorded processing state). This
    endpoint is restricted to curators."""
    from datetime import datetime, timezone
    transitions = db.sample_processing_states.get_state_transitions()
    grouped = {}
    for entry in transitions:
        if entry["from_state_tag"] is None or entry["to_state_tag"] is None:
            continue  # arrival events have no dwell time and the current state has no successor yet
        key = (entry["from_state_tag"], entry["to_state_tag"])
        grouped.setdefault(key, []).append(entry["duration_days"] if entry["duration_days"] is not None else 0.0)
    links = []
    for (from_state_tag, to_state_tag), durations in sorted(grouped.items()):
        ordered = sorted(durations)
        middle = len(ordered) // 2
        median = ordered[middle] if len(ordered) % 2 == 1 else (ordered[middle - 1] + ordered[middle]) / 2
        links.append({
            "from_state_tag": from_state_tag,
            "to_state_tag": to_state_tag,
            "samples": len(durations),
            "median_days": round(median, 1),
            "min_days": round(min(durations), 1),
            "max_days": round(max(durations), 1)})
    arrivals = {}
    for entry in transitions:
        if entry["from_state_tag"] is None and entry["to_state_tag"] is not None:
            arrivals[entry["to_state_tag"]] = arrivals.get(entry["to_state_tag"], 0) + 1
    arrival_links = [{"from_state_tag": None, "to_state_tag": to_state_tag, "samples": count,
                      "median_days": None, "min_days": None, "max_days": None}
                     for to_state_tag, count in sorted(arrivals.items())]
    return {"created_at": datetime.now(timezone.utc).timestamp() * 1000,
            "links": links + arrival_links}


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
    created_at = datetime.now(timezone.utc).timestamp() * 1000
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
            "created_at": created_at,
            "samples": samples,
            "cumulative": cumulative}
