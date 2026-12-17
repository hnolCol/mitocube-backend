from typing import List, Optional
import threading

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool

from config.models.parameter import APIParamString
from config.models.user import UserModel
from lib.database.Database import Database, get_db
from lib.database.abstract.Database import DatabaseABC
from services.paths.utils import getPathToResources
from services.users import get_user_from_token, is_user_admin
from setup_utils.kegg_pathways_import import UNIPROT_PROTEOME_TAG_PATTERN
from setup_utils.reactome_import import run as run_reactome_import

router = APIRouter(dependencies=[Depends(get_user_from_token)],
    prefix="/api/annotations/reactome",
    tags=["Annotations"],
)

_update_lock = threading.Lock()
_update_running = False


def _get_reactome_proteome_tags(db: DatabaseABC, proteome_tag: Optional[str] = None) -> List[str]:
    """Returns the proteomes a Reactome pathway update applies to.

    All UniProt reference proteomes in the database are considered (custom
    proteomes such as the ctrl proteome are ignored), unless specific proteome
    tags are given.

    Parameters
    ----------
    db : DatabaseABC
        The database facade.
    proteome_tag : Optional[str]
        Semicolon-separated UniProt proteome tags to restrict to. When omitted
        all UniProt reference proteomes in the database are returned.

    Returns
    -------
    List[str]
        The proteome tags to update.
    """
    if proteome_tag:
        return APIParamString(param=proteome_tag).param or []
    return [
        tag for tag in db.proteomes.find()
        if UNIPROT_PROTEOME_TAG_PATTERN.match(tag or "")
    ]


@router.get("/proteomes", response_model=List[str])
def get_reactome_proteomes(proteome_tag: Optional[str] = None, user: UserModel = Depends(is_user_admin), db: DatabaseABC = Depends(get_db)) -> List[str]:
    """Lists the proteomes the Reactome pathway annotation update applies to
    (all UniProt reference proteomes in the database, ignoring custom ones
    such as the ctrl proteome)."""
    proteome_tags = _get_reactome_proteome_tags(db, proteome_tag)
    if not proteome_tags:
        raise HTTPException(status_code=404, detail="No UniProt reference proteomes found in the database.")
    return proteome_tags


@router.post("/update")
def update_reactome(background_task: BackgroundTasks, proteome_tag: Optional[str] = None, user: UserModel = Depends(is_user_admin), db: DatabaseABC = Depends(get_db)):
    """Updates the Reactome pathway annotations for the given proteomes (or
    all UniProt reference proteomes in the database, ignoring custom ones
    such as the ctrl proteome). The pathways are downloaded from Reactome and
    inserted into one shared annotation group; the update runs in the
    background because the download can take several minutes. The database is
    only written after the download succeeded for all selected proteomes."""
    global _update_running
    proteome_tags = _get_reactome_proteome_tags(db, proteome_tag)
    if not proteome_tags:
        raise HTTPException(status_code=404, detail="No UniProt reference proteomes found in the database.")
    with _update_lock:
        if _update_running:
            raise HTTPException(status_code=409, detail="A Reactome pathway annotation update is already running. Please try again later.")
        _update_running = True
    background_task.add_task(_update_reactome_task, proteome_tags=proteome_tags, user_tag=user.tag, db=db)
    return {
        "message": f"The Reactome pathway annotations for proteome(s) {', '.join(proteome_tags)} are being updated in the background.",
        "proteome_tags": proteome_tags,
    }


async def _update_reactome_task(proteome_tags: List[str], user_tag: str, db: DatabaseABC):
    """Downloads the Reactome pathways for the given proteomes and inserts
    them as annotation groups. Runs as a background task so that long
    downloads are not killed by the server (e.g. gunicorn) request timeout.
    The import aborts before any database write when the download fails."""
    global _update_running

    try:
        await run_in_threadpool(
            run_reactome_import,
            proteome_tags=proteome_tags,
            resources_path=getPathToResources(),
            user_tag=user_tag,
            db=db,
        )
    except Exception as e:
        print(e)
        print(f"There was an error when updating the Reactome pathway annotations for proteomes {proteome_tags}: {e}")
    finally:
        with _update_lock:
            _update_running = False
