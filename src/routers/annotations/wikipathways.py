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
from setup_utils.wikipathways_import import UNIPROT_PROTEOME_TAG_PATTERN
from setup_utils.wikipathways_import import run as run_wikipathways_import

router = APIRouter(dependencies=[Depends(get_user_from_token)],
    prefix="/api/annotations/wikipathways",
    tags=["Annotations"],
)

_update_lock = threading.Lock()
_update_running = False


def _get_wikipathways_proteome_tags(db: DatabaseABC, proteome_tag: Optional[str] = None) -> List[str]:
    """Returns the proteomes a WikiPathways pathway update applies to.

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
def get_wikipathways_proteomes(proteome_tag: Optional[str] = None, user: UserModel = Depends(is_user_admin), db: DatabaseABC = Depends(get_db)) -> List[str]:
    """Lists the proteomes the WikiPathways pathway annotation update applies
    to (all UniProt reference proteomes in the database, ignoring custom ones
    such as the ctrl proteome)."""
    proteome_tags = _get_wikipathways_proteome_tags(db, proteome_tag)
    if not proteome_tags:
        raise HTTPException(status_code=404, detail="No UniProt reference proteomes found in the database.")
    return proteome_tags


@router.post("/update")
def update_wikipathways(background_task: BackgroundTasks, proteome_tag: Optional[str] = None, user: UserModel = Depends(is_user_admin), db: DatabaseABC = Depends(get_db)):
    """Updates the WikiPathways pathway annotations for the given proteomes
    (or all UniProt reference proteomes in the database, ignoring custom ones
    such as the ctrl proteome). The pathways are downloaded from WikiPathways
    and inserted into one shared annotation group; the update runs in the
    background because the download can take several minutes."""
    global _update_running
    proteome_tags = _get_wikipathways_proteome_tags(db, proteome_tag)
    if not proteome_tags:
        raise HTTPException(status_code=404, detail="No UniProt reference proteomes found in the database.")
    with _update_lock:
        if _update_running:
            raise HTTPException(status_code=409, detail="A WikiPathways pathway annotation update is already running. Please try again later.")
        _update_running = True
    background_task.add_task(_update_wikipathways_task, proteome_tags=proteome_tags, user_tag=user.tag, db=db)
    return {
        "message": f"The WikiPathways pathway annotations for proteome(s) {', '.join(proteome_tags)} are being updated in the background.",
        "proteome_tags": proteome_tags,
    }


async def _update_wikipathways_task(proteome_tags: List[str], user_tag: str, db: DatabaseABC):
    """Downloads the WikiPathways pathways for the given proteomes and
    inserts them as annotation groups. Runs as a background task so that long
    downloads are not killed by the server (e.g. gunicorn) request timeout."""
    global _update_running

    try:
        await run_in_threadpool(
            run_wikipathways_import,
            proteome_tags=proteome_tags,
            resources_path=getPathToResources(),
            user_tag=user_tag,
            db=db,
        )
    except Exception as e:
        print(e)
        print(f"There was an error when updating the WikiPathways pathway annotations for proteomes {proteome_tags}: {e}")
    finally:
        with _update_lock:
            _update_running = False
