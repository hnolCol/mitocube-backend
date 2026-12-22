from typing import Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException

from lib.database.Database import get_db
from lib.database.abstract.Database import DatabaseABC
from config.models.user import UserModel
from services.users import get_user_from_token
from services.submission import check_submission_access


router = APIRouter(dependencies=[Depends(get_user_from_token)],
    prefix="/api/submissions/analysis",
    tags=["Submission","Analysis","PTM Sites"]
)


@router.get("/{submission_tag}/sites")
def get_collapsed_sites(submission_tag : str, aggregation : Literal["sum","mean"] = "sum", sample_tags : str = None, unimod_ids : str = None, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> Dict:
    """
    Returns the PTM site level features of a submission collapsed from the modified precursor
    quantifications. Single sites are quantified from their uniquely assignable supporting
    precursors; precursors carrying the modification at multiple positions form their own
    multi-site feature (kind 'multi_site') which maps to each of its constituent sites.
    A feature has a value for a sample iff at least one supporting precursor is quantified
    in it (missing values are the non-existence of the [:QUANTIFIED] link, no NaN is written).
    Multiple supporting precursors are aggregated by sum (default) or mean.

    Returns the long-format values (feature_tag, sample_tag, value) and the feature metadata
    (feature_tag, kind, maps_to, protein_group_tag, modification, precursor_count).
    """
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    if db.ptm_sites.count(submission_tag = submission_tag) == 0 and not db.ptm_sites.has_collapsed_sites(submission_tag):
        raise HTTPException(status_code=404, detail="No PTM site quantification found for this submission.")

    parsed_sample_tags : Optional[List[str]] = None
    if sample_tags is not None:
        parsed_sample_tags = [tag for tag in sample_tags.split(";") if tag]
        if len(parsed_sample_tags) == 0:
            parsed_sample_tags = None

    parsed_unimod_ids : Optional[List[int]] = None
    if unimod_ids is not None:
        parsed_unimod_ids = [int(unimod_id.strip()) for unimod_id in unimod_ids.replace(",", ";").split(";") if unimod_id.strip()]
        if len(parsed_unimod_ids) == 0:
            parsed_unimod_ids = None

    frame, metadata = db.ptm_sites.collapse(submission_tag = submission_tag, aggregation = aggregation, sample_tags = parsed_sample_tags, use_sample_tags = True, unimod_ids = parsed_unimod_ids)
    return {
        "aggregation" : aggregation,
        "submission_tag" : submission_tag,
        "unimod_ids" : parsed_unimod_ids,
        "features" : metadata,
        "values" : frame.to_dict(orient = "records"),
    }
