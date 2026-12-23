from fastapi import APIRouter, Depends, HTTPException
from lib.database.Database import get_db
from lib.database.abstract.Database import DatabaseABC
from typing import List
from config.models.user import UserModel
from config.models.performance import QCStandardInsertModel, QCStandardUpdateModel, QCStandardResponseModel
from services.users import is_user_at_least_curator, get_user_from_token


router = APIRouter(dependencies=[Depends(get_user_from_token)],
    prefix="/api/standards",
    tags=["Performance", "QCStandards"])


@router.get("", summary="Returns the QC standards. Requires at least curator rights.")
def get_standards(vendor : str = None, user : UserModel = Depends(is_user_at_least_curator), db : DatabaseABC = Depends(get_db)) -> List[QCStandardResponseModel]:
    """
    Returns the QC standards, optionally filtered by vendor.

    Parameters
    ----------
    vendor : str, optional
        The vendor of the standard, by default None
    user : UserModel, optional
        The user that is extracted by the token, by default Depends(is_user_at_least_curator)

    Returns
    -------
    List[QCStandardResponseModel]
        The QC standards, including their tags and linked condition application tags.
    """
    return db.qc.get_standards(vendor = vendor)


@router.get("/{standard_tag}", summary="Returns a QC standard by its tag. Requires at least curator rights.")
def get_standard(standard_tag : str, user : UserModel = Depends(is_user_at_least_curator), db : DatabaseABC = Depends(get_db)) -> QCStandardResponseModel:
    """
    Returns a QC standard by its tag.

    Parameters
    ----------
    standard_tag : str
        The tag of the standard.
    user : UserModel, optional
        The user that is extracted by the token, by default Depends(is_user_at_least_curator)

    Returns
    -------
    QCStandardResponseModel
        The standard.

    Raises
    ------
    HTTPException
        If the standard does not exist.
    """
    standards = [s for s in db.qc.get_standards() if s.tag == standard_tag]
    if not standards: raise HTTPException(status_code=404, detail=f"QC standard with tag {standard_tag} not found.")
    return standards[0]


@router.post("/insert", summary="Inserts a QC standard. The tag is calculated as a hash of name and vendor. Requires at least curator rights.")
def insert_standard(standard : QCStandardInsertModel, user : UserModel = Depends(is_user_at_least_curator), db : DatabaseABC = Depends(get_db)) -> str:
    """
    Inserts a QC standard into the database. The tag is calculated server-side as a hash
    of the identity fields (name, vendor). Inserting an existing name/vendor combination
    is idempotent and does not overwrite the mutable metadata (description, prefix).

    Parameters
    ----------
    standard : QCStandardInsertModel
        The standard to insert (name, vendor, description, prefix).
    user : UserModel, optional
        The user that is extracted by the token, by default Depends(is_user_at_least_curator)

    Returns
    -------
    str
        The tag of the standard.
    """
    return db.qc.insert_standard(standard = standard)


@router.put("/{standard_tag}", summary="Updates the mutable metadata (description, prefix) of a QC standard. Requires at least curator rights.")
def update_standard(standard_tag : str, standard : QCStandardUpdateModel, user : UserModel = Depends(is_user_at_least_curator), db : DatabaseABC = Depends(get_db)) -> bool:
    """
    Updates the mutable metadata (description, prefix) of a QC standard. The identity
    fields (name, vendor) and hence the tag are immutable. Fields that are not provided
    are left unchanged, fields explicitly set to null are cleared.

    Parameters
    ----------
    standard_tag : str
        The tag of the standard.
    standard : QCStandardUpdateModel
        The fields to update.
    user : UserModel, optional
        The user that is extracted by the token, by default Depends(is_user_at_least_curator)

    Returns
    -------
    bool
        True if the standard was updated.

    Raises
    ------
    HTTPException
        If the standard does not exist (404).
    """
    if not db.qc.standard_exists(tag = standard_tag): raise HTTPException(status_code=404, detail=f"QC standard with tag {standard_tag} not found.")
    return db.qc.update_standard(tag = standard_tag, standard = standard)


@router.put("/{standard_tag}/condition_applications", summary="Replaces the condition applications linked to a QC standard. Requires at least curator rights.")
def set_standard_condition_applications(standard_tag : str, condition_application_tags : List[str], user : UserModel = Depends(is_user_at_least_curator), db : DatabaseABC = Depends(get_db)) -> bool:
    """
    Replaces the condition applications linked to a QC standard. New QC runs inserted for
    this standard copy these condition applications. Condition applications linked to
    existing QC runs are not affected. An empty list removes all links.

    Parameters
    ----------
    standard_tag : str
        The tag of the standard.
    condition_application_tags : List[str]
        The tags of the condition applications to link.
    user : UserModel, optional
        The user that is extracted by the token, by default Depends(is_user_at_least_curator)

    Returns
    -------
    bool
        True if the links were set.

    Raises
    ------
    HTTPException
        If the standard does not exist (404) or any of the condition applications does not exist (404).
    """
    if not db.qc.standard_exists(tag = standard_tag): raise HTTPException(status_code=404, detail=f"QC standard with tag {standard_tag} not found.")
    for ca_tag in condition_application_tags:
        if not db.condition_applications.exists(tag = ca_tag): raise HTTPException(status_code=404, detail=f"Condition application with tag {ca_tag} not found.")
    return db.qc.set_standard_condition_applications(tag = standard_tag, condition_application_tags = condition_application_tags)


@router.delete("/{standard_tag}", summary="Deletes a QC standard. Requires at least curator rights.")
def delete_standard(standard_tag : str, user : UserModel = Depends(is_user_at_least_curator), db : DatabaseABC = Depends(get_db)) -> bool:
    """
    Deletes a QC standard and its condition application links. A standard can only be
    deleted if no QC run is linked to it.

    Parameters
    ----------
    standard_tag : str
        The tag of the standard to delete.
    user : UserModel, optional
        The user that is extracted by the token, by default Depends(is_user_at_least_curator)

    Returns
    -------
    bool
        True if the standard was deleted.

    Raises
    ------
    HTTPException
        If the standard does not exist (404) or is still linked to QC runs (409).
    """
    if not db.qc.standard_exists(tag = standard_tag): raise HTTPException(status_code=404, detail=f"QC standard with tag {standard_tag} not found.")
    if not db.qc.delete_standard(tag = standard_tag): raise HTTPException(status_code=409, detail=f"QC standard with tag {standard_tag} is still linked to QC runs and cannot be deleted.")
    return True
