from typing import Dict, List

from fastapi import APIRouter, Depends, HTTPException

from config.models.states import StateInsertModel, StateUpdateModel

from lib.database.Database import get_db
from lib.database.abstract.Database import DatabaseABC
from lib.database.abstract.States import SUBMISSION_STATES, PROCESSING_STATES

from services.states import coerce_state_tag
from services.users import get_user_from_token, is_user_admin


router = APIRouter(dependencies=[Depends(get_user_from_token)],
    prefix="/api/states",
    tags=["States"],
    )


def _get_state_or_404(db: DatabaseABC, kind: str, state_tag) -> Dict:
    tag = coerce_state_tag(state_tag)
    state = db.states.get_state(kind=kind, state_tag=tag)
    if state is None:
        raise HTTPException(status_code=404, detail="The state was not found.")
    return state


@router.get('/submissions', summary="Returns all submission states with their tag, name, color and whether they are in use.")
def get_submission_states(db: DatabaseABC = Depends(get_db)) -> List[Dict]:
    return db.states.list_states(kind=SUBMISSION_STATES)


@router.get('/processings', summary="Returns all sample processing states with their tag, name, color and whether they are in use.")
def get_processing_states(db: DatabaseABC = Depends(get_db)) -> List[Dict]:
    return db.states.list_states(kind=PROCESSING_STATES)


@router.post('/submissions', summary="Creates a new submission state. The tag (display order) can be chosen and is optional. Requires admin rights.")
def add_submission_state(state: StateInsertModel, user=Depends(is_user_admin), db: DatabaseABC = Depends(get_db)) -> Dict:
    try:
        return db.states.add_state(kind=SUBMISSION_STATES, name=state.name, color=state.color, state_tag=state.tag)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error))


@router.post('/processings', summary="Creates a new sample processing state. The tag (display order) can be chosen and is optional. Requires admin rights.")
def add_processing_state(state: StateInsertModel, user=Depends(is_user_admin), db: DatabaseABC = Depends(get_db)) -> Dict:
    try:
        return db.states.add_state(kind=PROCESSING_STATES, name=state.name, color=state.color, state_tag=state.tag)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error))


@router.patch('/submissions/{state_tag}', summary="Updates the name and/or color of a submission state. The tag is immutable. Requires admin rights.")
def update_submission_state(state_tag, update: StateUpdateModel, user=Depends(is_user_admin), db: DatabaseABC = Depends(get_db)) -> Dict:
    tag = coerce_state_tag(state_tag)
    try:
        return db.states.update_state(kind=SUBMISSION_STATES, state_tag=tag, name=update.name, color=update.color)
    except KeyError:
        raise HTTPException(status_code=404, detail="The state was not found.")
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error))


@router.patch('/processings/{state_tag}', summary="Updates the name and/or color of a sample processing state. The tag is immutable. Requires admin rights.")
def update_processing_state(state_tag, update: StateUpdateModel, user=Depends(is_user_admin), db: DatabaseABC = Depends(get_db)) -> Dict:
    tag = coerce_state_tag(state_tag)
    try:
        return db.states.update_state(kind=PROCESSING_STATES, state_tag=tag, name=update.name, color=update.color)
    except KeyError:
        raise HTTPException(status_code=404, detail="The state was not found.")
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error))


@router.delete('/submissions/{state_tag}', summary="Deletes a submission state. States that are used by a submission (or required by an attribute) can not be deleted. Requires admin rights.")
def delete_submission_state(state_tag, user=Depends(is_user_admin), db: DatabaseABC = Depends(get_db)) -> Dict:
    tag = coerce_state_tag(state_tag)
    try:
        db.states.delete_state(kind=SUBMISSION_STATES, state_tag=tag)
    except KeyError:
        raise HTTPException(status_code=404, detail="The state was not found.")
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error))
    return {"tag": tag}


@router.delete('/processings/{state_tag}', summary="Deletes a sample processing state. States that are used by a sample can not be deleted. Requires admin rights.")
def delete_processing_state(state_tag, user=Depends(is_user_admin), db: DatabaseABC = Depends(get_db)) -> Dict:
    tag = coerce_state_tag(state_tag)
    try:
        db.states.delete_state(kind=PROCESSING_STATES, state_tag=tag)
    except KeyError:
        raise HTTPException(status_code=404, detail="The state was not found.")
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error))
    return {"tag": tag}


@router.get('/samples/{state_tag}/name')
def get_sample_state_name(state_tag, db: DatabaseABC = Depends(get_db)) -> str:
    """Returns the name of the sample processing state for the given state tag."""
    state = _get_state_or_404(db, PROCESSING_STATES, state_tag)
    return state["name"]


@router.get('/samples/{state_tag}/color')
def get_sample_state_color(state_tag, db: DatabaseABC = Depends(get_db)) -> str:
    """Returns the color of the sample processing state for the given state tag."""
    state = _get_state_or_404(db, PROCESSING_STATES, state_tag)
    return state["color"]


@router.get('/{state_tag}/name')
def get_state_name(state_tag, db: DatabaseABC = Depends(get_db)) -> str:
    """Returns the name of the submission state for the given state tag."""
    state = _get_state_or_404(db, SUBMISSION_STATES, state_tag)
    return state["name"]


@router.get('/{state_tag}/color')
def get_state_color(state_tag, db: DatabaseABC = Depends(get_db)) -> str:
    """Returns the color of the submission state for the given state tag."""
    state = _get_state_or_404(db, SUBMISSION_STATES, state_tag)
    return state["color"]
