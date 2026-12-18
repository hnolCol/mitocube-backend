from fastapi import APIRouter, Depends, HTTPException
from typing import List, Optional

from lib.database.Database import get_db
from lib.database.abstract.Database import DatabaseABC
from config.models.user import UserModel
from config.models.modifications import ModificationBaseModel, ModificationInsertModel, ModificationResponseModel
from config.enums.users.roles import UserRolesEnum

from services.users import get_user_from_token, is_user_at_least_group_curator


router = APIRouter(dependencies=[Depends(get_user_from_token)],
    prefix="/api/modifications",
    tags=["Modifications"]
)


@router.post("")
def insert_modification(modification: ModificationInsertModel, user: UserModel = Depends(is_user_at_least_group_curator), db: DatabaseABC = Depends(get_db)) -> bool:
    "Inserts a new modification trait (dual-label :Modification:Trait) into the database. Returns True if successful, False otherwise."
    if db.modifications.exists(trait_tag=modification.tag):
        raise HTTPException(status_code=500, detail="A modification with the same tag exists already. Check if the modification is not already present before proceeding.")
    try:
        return db.modifications.insert(modification)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("")
def get_modifications(attribute_tag: Optional[str] = None, include_hidden: bool = True, limit: Optional[int] = None, user: UserModel = Depends(get_user_from_token), db: DatabaseABC = Depends(get_db)) -> List[ModificationResponseModel]:
    "Returns the stored modifications, optionally filtered by their parent attribute tag. Hidden modifications are only returned to curators and above."
    include_hidden = include_hidden and user.role >= UserRolesEnum.CURATOR
    return db.modifications.get_all(attribute_tag=attribute_tag, include_hidden=include_hidden, limit=limit)


@router.get("/q")
def query_modifications(search_string: str, attribute_tag: Optional[str] = None, limit: int = 50, user: UserModel = Depends(get_user_from_token), db: DatabaseABC = Depends(get_db)) -> List[str]:
    "Queries the modification database and returns the tags that match the search string. An empty search string returns all modification tags."
    if search_string == "":
        return [m.tag for m in db.modifications.get_all(attribute_tag=attribute_tag, limit=limit)]
    return db.modifications.find(search_string=search_string, attribute_tag=attribute_tag, limit=limit)


@router.get("/count")
def get_modification_count(attribute_tag: Optional[str] = None, user: UserModel = Depends(get_user_from_token), db: DatabaseABC = Depends(get_db)) -> int:
    "Returns the number of stored modifications, optionally restricted to one attribute."
    return db.modifications.count(attribute_tag=attribute_tag)


@router.get("/{trait_tag}")
def get_modification(trait_tag: str, user: UserModel = Depends(get_user_from_token), db: DatabaseABC = Depends(get_db)) -> ModificationResponseModel:
    "Returns the modification with the given trait tag."
    modification = db.modifications.get(trait_tag=trait_tag)
    if modification is None:
        raise HTTPException(status_code=404, detail="Modification not found.")
    return modification


@router.patch("/{trait_tag}")
def update_modification(trait_tag: str, modification: ModificationBaseModel, user: UserModel = Depends(is_user_at_least_group_curator), db: DatabaseABC = Depends(get_db)) -> bool:
    "Updates an existing modification. Returns True if successful, False otherwise."
    if not db.modifications.exists(trait_tag=trait_tag):
        raise HTTPException(status_code=404, detail="Modification not found.")
    try:
        return db.modifications.update(trait_tag=trait_tag, modification=modification)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/{trait_tag}")
def delete_modification(trait_tag: str, user: UserModel = Depends(is_user_at_least_group_curator), db: DatabaseABC = Depends(get_db)) -> bool:
    "Deletes a modification if it is not referenced by any condition application. Returns True if successful, False otherwise."
    try:
        return db.modifications.delete(trait_tag=trait_tag)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
