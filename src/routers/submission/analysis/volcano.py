
from typing import Literal
from fastapi import APIRouter, Depends, BackgroundTasks, HTTPException, Query
from lib.database.Database import get_db
from lib.database.abstract.Database import DatabaseABC
from config.models.user import UserModel
from config.enums.states import SubmissionStatesEnums
from services.users import get_user_from_token
from services.submission import check_submission_access
from config.exceptions.HTTPExceptions import submission_tag_not_found, no_data_found_http_exception

from lib.data.statistic.Ttest import Ttest
from scipy.stats import ttest_ind, false_discovery_control
from config.models.dataset.pca import DatasetPCAResponse
import pandas as pd 
import numpy as np 
import re

router = APIRouter(dependencies=[Depends(get_user_from_token)],
    prefix="/api/submissions/analysis",
    tags=["Submission"],
    )


def handle_pairwise(submission_tag: str, annotation_tag: str, sample_tags: list, sample_tags_left: list, sample_tags_right: list, suffix: str, equal_variance: bool, fdr: float, db : DatabaseABC, level : Literal["protein","ptm_site"] = "protein", unimod_ids : list = None):
    dt = db.get_datatable(tag = submission_tag, annotation_tag= annotation_tag, sample_tags=sample_tags, use_sample_tags=True, level=level, ptm_unimod_ids = unimod_ids if level == "ptm_site" else None)
    if dt.empty:
        raise HTTPException(status_code=404, detail="No data found for the given submission and annotation tag. Ensure that the annotation tag is correct and that there is data available. Double check the ca_tags please.") 
    if sample_tags_left.size < 2 or sample_tags_right.size < 2:
        raise HTTPException(status_code=400, detail="At least two samples are required in each group for t-test.")
    
    X = dt.loc[:,sample_tags_left]
    Y = dt.loc[:,sample_tags_right]

    T,p = ttest_ind(X, Y, nan_policy="omit", axis=1, equal_var=equal_variance)
    p_value_name = f"p-value"
        
    #create data frame with the t-test statistics 
    stats = pd.DataFrame(
            {f"t-value {suffix}" : T, 
             p_value_name : p, 
             "tag" : dt.index,
             f"log2FC {suffix}" : X.mean(axis=1) - Y.mean(axis=1)
            }, 
            columns=[f"t-value {suffix}",p_value_name,"tag", f"log2FC {suffix}"]
            ).dropna(subset=[p_value_name])
    stats.loc[:,f"-log10 p-value {suffix}"] = -np.log10(stats.loc[:,p_value_name])
    stats.loc[:,f"fdr {suffix}"] = false_discovery_control(stats[p_value_name].values)
    stats.loc[:,f"Significant {suffix}"] = stats.loc[:,f"fdr {suffix}"] <= fdr
    return stats 

#pca endpoints
@router.get("/{submission_tag}/volcano",
            tags=["Dimensional reduction","Volcano"])
def get_dataset_volcano(submission_tag : str, 
                        ca_tag_left : str, 
                        ca_tag_right : str,
                        within_attribute_tags : str = None,
                        within_ca_tags : str = None,      
                        impute : bool = True,
                        annotation_tag : str = None, 
                        equal_variance : bool = True,
                        fdr : float = 0.05,
                        level : Literal["protein","ptm_site"] = "protein",
                        unimod_ids : str = None,
                        user : UserModel = Depends(get_user_from_token),
                        db : DatabaseABC = Depends(get_db)
                  ):
    """
    Returns the result for a volcano plot
    
    Parameters
    ----------
    submission_tag : str
        The submission tag associated with the dataset.
    attribute_tag : str
        The attribute tag to compare.
    ca_tag_left : str
        The condition application tag for the left side of the comparison. For multiple tags, separate by ";"
    ca_tag_right : str
        The condition application tag for the right side of the comparison. For multiple tags, separate by ";"
    within_trait_tag : str, optional
        The trait tag to use for within-sample comparison, by default None
    impute : bool, optional
        If True, missing values are imputed, by default True
    annotation_tag : str, optional
        The annotation tag to use for filtering samples, by default None    
    """

    
    
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    if level == "ptm_site":
        data_exist = db.ptm_sites.count(submission_tag = submission_tag) > 0 or db.ptm_sites.has_collapsed_sites(submission_tag)
    else:
        data_exist = db.submissions.quantification_exists(tag = submission_tag, type = "protein_groups")
    if not data_exist:  return no_data_found_http_exception
        
    if ca_tag_left == ca_tag_right:
        raise HTTPException(status_code=400, detail="Left and right condition application tags must be different.")
    sample_tags_left, sample_tags_right, sample_tags, suffix, ca_left_text, ca_right_text, attribute_tag =  db.samples.handle_comparison(submission_tag=submission_tag, ca_tag_left=ca_tag_left, ca_tag_right=ca_tag_right, within_attribute_tags=within_attribute_tags, within_ca_tags=within_ca_tags, annotation_tag=annotation_tag)
        
    # check if sample tags not empty 


    parsed_unimod_ids = [int(u.strip()) for u in unimod_ids.replace(",", ";").split(";") if u.strip()] if unimod_ids else None
    stats = handle_pairwise(submission_tag=submission_tag, annotation_tag=annotation_tag, sample_tags=sample_tags, sample_tags_left=sample_tags_left, sample_tags_right=sample_tags_right, suffix=suffix, equal_variance=equal_variance, fdr=fdr, db = db, level = level, unimod_ids = parsed_unimod_ids)
    
    return {"stats" : stats.to_dict(orient="records"), 
            "suffix" : suffix, 
            "ca_tag_left": ca_tag_left, 
            "ca_tag_right": ca_tag_right, 
            "attribute_tag": attribute_tag, 
            "impute" : impute,
            "annotation_tag" : annotation_tag}
