from fastapi import APIRouter, Depends, BackgroundTasks, HTTPException, Query
from lib.database.abstract.Database import DatabaseABC
from config.models.user import UserModel
from config.models.conditions_applications import ConditionApplicationAttributeModel
from config.models.samples import SampleUpdateModel, SampleCommentModel
from services.users import get_user_from_token, is_creator_of_submission_or_curator
from services.submission import check_submission_access
from lib.database.Database import get_db
from typing import List, Dict, Optional


router = APIRouter(dependencies=[Depends(get_user_from_token)],
    prefix="/api/samples",
    tags=["Samples", "Condition Applications"],
    )


@router.get("/count", summary="Get the total number of samples in the database.")
def get_sample_count(protein_group_tag : str = None, submission_tag : str = None, genotype_tag : str = None, trait_tag : str = None, has_protein_quantification : bool = False, has_peptide_quantification : bool = False, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> int:
    "Returns the total number of samples in the database."
    if submission_tag is not None:
        check_submission_access(submission_tag = submission_tag, user = user, db = db)
    return db.samples.count(protein_group_tag=protein_group_tag, submission_tag=submission_tag, trait_tag=trait_tag, has_protein_quantification=has_protein_quantification, has_peptide_quantification=has_peptide_quantification)



@router.get("/{sample_tag}")
def get_sample(sample_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)):
    "Returns the sample information for a given sample tag."
    if not db.samples.exists(tag = sample_tag):
        raise HTTPException(status_code=404, detail=f"No sample found for tag {sample_tag}")
    
    sample = db.samples.get(tag=sample_tag)
    if sample is None:
        raise HTTPException(status_code=404, detail=f"Sample found for tag {sample_tag} but the DB returned None")
    return sample 

@router.get("/{sample_tag}/ca")
def get_sample_condition_applications(sample_tag: str, group_by_attribute : bool = True, user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List[str]|List[ConditionApplicationAttributeModel]:
    "Return the condition applications for a given sample."
    res = db.samples.get_condition_applications(tag=sample_tag, group_by_attribute=group_by_attribute)
    return res


@router.get("/{sample_tag}/genotype")
def get_sample_genotype(sample_tag : str, user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List[str]:
    "Return the genotype for the given sample."
    return db.samples.get_sample_genotype(tag = sample_tag)


# @router.put("/{sample_tag}")
# def update_sample(sample_tag: str, data: SampleUpdateModel, user: UserModel = Depends(get_user_from_token)) -> bool:
#     if not db.samples.exists(tag=sample_tag):
#         raise HTTPException(status_code=404, detail=f"No sample found for tag {sample_tag}")
#     db.samples.update(
#         tag=sample_tag,
#         genotype_tag=data.genotype_tag,
#         condition_applications=data.condition_applications
#     )
#     if data.replicate is not None:
#         db.samples.set_replicate(tag=sample_tag, replicate=data.replicate)
#     return True


@router.put("/{sample_tag}")
def update_sample(sample_tag: str, data: SampleUpdateModel, user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> bool:
    if not db.samples.exists(tag=sample_tag):
        raise HTTPException(status_code=404, detail=f"No sample found for tag {sample_tag}")
    db.samples.update(tag=sample_tag, data=data)
    return True


def check_sample_access(sample_tag : str, user : UserModel, db : DatabaseABC) -> None:
    "Checks that the user has access to the submission the sample belongs to."
    submission_tag = db.samples.get_submission_tag(tag = sample_tag)
    if submission_tag is None:
        raise HTTPException(status_code=404, detail=f"No submission found for sample tag {sample_tag}")
    check_submission_access(submission_tag = submission_tag, user = user, db = db)


def check_sample_edit_access(sample_tag : str, user : UserModel, db : DatabaseABC) -> None:
    "Checks that the user may change analysis-relevant sample state (lost/excluded): only the submission creator, a group curator with access to the submission, a curator or an admin."
    submission_tag = db.samples.get_submission_tag(tag = sample_tag)
    if submission_tag is None:
        raise HTTPException(status_code=404, detail=f"No submission found for sample tag {sample_tag}")
    is_creator_of_submission_or_curator(submission_tag = submission_tag, user = user, db = db)


@router.patch("/{sample_tag}/exclude", summary="Exclude or include a sample from statistical analysis.")
def set_sample_excluded(sample_tag: str, excluded: bool = True, user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> bool:
    "Sets Sample.excluded. Excluded samples are ignored when computing quantification statistics/distributions. Only the submission creator, group curators with access, curators and admins may change this."
    if not db.samples.exists(tag=sample_tag):
        raise HTTPException(status_code=404, detail=f"No sample found for tag {sample_tag}")
    check_sample_edit_access(sample_tag = sample_tag, user = user, db = db)
    return db.samples.set_excluded(tag=sample_tag, excluded=excluded)


@router.patch("/{sample_tag}/lost", summary="Mark a sample as lost or found.")
def set_sample_lost(sample_tag: str, lost: bool = True, user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> bool:
    "Sets Sample.lost. Lost samples (e.g. lost, corrupted or otherwise unusable) are ignored when computing quantification statistics/distributions and can be filtered out when listing samples of a submission. Only the submission creator, group curators with access, curators and admins may change this."
    if not db.samples.exists(tag=sample_tag):
        raise HTTPException(status_code=404, detail=f"No sample found for tag {sample_tag}")
    check_sample_edit_access(sample_tag = sample_tag, user = user, db = db)
    return db.samples.set_lost(tag=sample_tag, lost=lost)


@router.post("/{sample_tag}/comments", summary="Add a comment to a sample.")
def insert_sample_comment(sample_tag: str, comment : SampleCommentModel, user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> bool:
    "Adds a comment to the sample. Comments are stored as separate Comment nodes (linked via HAS_COMMENT) and are not loaded with the sample itself."
    if not db.samples.exists(tag=sample_tag):
        raise HTTPException(status_code=404, detail=f"No sample found for tag {sample_tag}")
    check_sample_access(sample_tag = sample_tag, user = user, db = db)
    comment.user_tag = user.tag
    return db.samples.insert_comment(tag=sample_tag, comment=comment)


@router.get("/{sample_tag}/comments", summary="Get all comments of a sample.")
def get_sample_comments(sample_tag: str, user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List[SampleCommentModel]:
    "Returns the comments of the sample ordered by creation date."
    if not db.samples.exists(tag=sample_tag):
        raise HTTPException(status_code=404, detail=f"No sample found for tag {sample_tag}")
    check_sample_access(sample_tag = sample_tag, user = user, db = db)
    return db.samples.get_comments(tag=sample_tag)


@router.get("/submissions/{submission_tag}/stats/outdated", summary="Checks if the cached statistics for this submission are outdated (e.g. after excluding/including samples).")
def get_stats_outdated(submission_tag: str, user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> bool:
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    return db.submissions.get_stats_outdated(tag=submission_tag)

@router.get("/submissions/{submission_tag}/export", summary="Get sample export data (sample_tag, sample_name, replicate, genotype, condition applications) for download.")
def get_samples_export(submission_tag: str, user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List[Dict]:
    "Returns one row per sample with resolved genotype/condition-application text for CSV/TSV export."
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    df = db.samples.get_samples_export_data(submission_tag=submission_tag, include_sample_name=True)
    return df.to_dict(orient="records")