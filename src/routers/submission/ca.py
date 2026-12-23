

from fastapi import APIRouter, Depends, BackgroundTasks, HTTPException, Query
from lib.database.Database import get_db
from lib.database.abstract.Database import DatabaseABC
from collections import OrderedDict
from config.models.user import UserModel
from config.models.attributes import AttributeTree
from config.models.conditions_applications import ConditionApplicationAttributeModel, ConditionApplicationStateAttributeModel, ConditionApplicationStateModel, ConditionApplicationTreeModel
from services.random_generators import get_random_string
from config.exceptions.HTTPExceptions import tag_not_found
from services.users import get_user_from_token, is_creator_of_submission_or_curator
from services.submission import check_submission_access
from services.notifications import notify_subscribers
from config.enums.notifications import NotificationEventsEnum
from config.settings.general import get_general_settings
from services.attribute_hierarchy import validate_attribute_trees
from typing import List, Dict, OrderedDict
import pandas as pd

from config.models.parameter import APIParamString 

def transform_for_ui(item : ConditionApplicationTreeModel, r : List = None, ca_id : str = None) -> List[Dict]:


    return {"type" : "attribute",
        "id" : ca_id,
        "tag" : item.attribute_tag,
        "children" : [
            {
                "type" : "trait",
                "tag" : item.trait_tag,
                "value" : item.value,
                "id" : ca_id,
                "children" : [transform_for_ui(item = child, ca_id=ca_id) for child in item.children]
            }
        ]
    }


def merge_siblings(nodes):
    """Merge sibling nodes that share the same (type, tag, value),
    pooling their children together. Recurses into children."""
    grouped = OrderedDict()

    for node in nodes:
        key = (node['type'], node['tag'], node.get('value'))
        if key not in grouped:
            new_node = dict(node)      # shallow copy
            new_node['children'] = []  # will fill in below
            grouped[key] = new_node
        grouped[key]['children'].extend(node['children'])

    # recurse so children get merged too, at every depth
    for node in grouped.values():
        node['children'] = merge_siblings(node['children'])

    return list(grouped.values())


router = APIRouter(dependencies=[Depends(get_user_from_token)],
    prefix="/api/submissions",
    tags=["Condition Applications"],
    )

@router.get("/{submission_tag}/ca")
def get_submission_condition_applications(submission_tag: str, attribute_tags : str = None, group_by_attribute : bool = False, group_by_min_state : bool = False, user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List[str]|List[ConditionApplicationAttributeModel]|List[ConditionApplicationStateModel]|List[ConditionApplicationStateAttributeModel]:
    "Return the condition applications for a given submission."
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    return db.submissions.get_conditions_applications(submission_tag, attribute_tags=APIParamString(param=attribute_tags).param, group_by_attribute=group_by_attribute, group_by_min_state=group_by_min_state)


@router.get("/{submission_tag}/ca/attributes")
def get_submission_condition_application_attributes(submission_tag: str, include_genotypes : bool = True, user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List[str]:
    "Return the condition application attributes for a given submission."
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    ca_tags = db.submissions.get_conditions_applications(submission_tag, group_by_attribute=False)
    attribute_tags = [db.condition_applications.get_attribute(ca_tag) for ca_tag in ca_tags]
    if include_genotypes and db.submissions.has_genotypes(tag = submission_tag):
        attribute_tags = ["att_genotype"] + attribute_tags
    return [attr_tag for attr_tag in attribute_tags if attr_tag is not None]



@router.get("/{submission_tag}/samples/ca")
def get_submission_sample_condition_applications(submission_tag: str, attribute_tags : str = None, return_unique: bool = False, include_genotype : bool = True, user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List|OrderedDict:
    """Return the condition applications for samples of a given submission.
    Parameters
    ----------
    submission_tag : str
        The tag of the submission to get the condition applications for.
    attribute_tags : str, optional
        If provided, only condition applications with the given attribute tags are returned. By default, None, which means that condition applications of all attributes are returned. Multiple attribute tags can be provided as a
        semicolon-separated string.
    return_unique : bool, optional
        If True, only unique condition application tags are returned. By default, False, which means that a list of sample_tag and the associated ca_tags is returned. If True, a list with unique ca_tags across all samples is returned.
    user : UserModel, optional
        The user to get the condition applications for. By default, the user is extracted from the token.
    Returns
    -------
    List|Dict
        A list of condition application tags for the samples of the submission. If return_unique is False, a list of dictionaries with sample_tag and the associated ca_tags is returned. If return_unique is True, a dictionary with unique ca_tags acrross attribute_tags is returned 
    """
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    sample_tags = db.submissions.get_samples(tag = submission_tag)  #get samples 
    genotype_exists = db.submissions.has_genotypes(tag = submission_tag)
    requested_attribute_tags = APIParamString(param=attribute_tags).param
    r = []
    if return_unique:
        ca_df = db.samples.get_condition_applications_by_sample_for_submission(submission_tag=submission_tag, join=None, pivot=False, sort_ca_tags=True, return_sample_index=False)
        if genotype_exists:
            genotypes = db.samples.get_genotypes_by_sample_for_submission(submission_tag=submission_tag, join=None, pivot=False, sort_ca_tags=True, return_sample_index=False)
    else:
        ca_df = None
        genotypes = None
    for sample_tag in sample_tags:
        
        ri = {"tag" : sample_tag}
        if return_unique and ca_df is not None and sample_tag in ca_df.index:
            rows = ca_df.loc[sample_tag]
            if isinstance(rows, pd.DataFrame):
                for _, row in rows.iterrows():
                    if requested_attribute_tags is None or row["attribute_tag"] in requested_attribute_tags:
                        ri[row["attribute_tag"]] = row["condition_tags"]
            else:
                if requested_attribute_tags is None or rows["attribute_tag"] in requested_attribute_tags:
                    ri[rows["attribute_tag"]] = rows["condition_tags"]
            if genotype_exists and genotypes is not None and sample_tag in genotypes.index:
                genotype_rows = genotypes.loc[sample_tag]
                genotype_tags = genotype_rows["condition_tags"] if hasattr(genotype_rows, "keys") else [genotype_rows]
                ri["att_genotype"] = genotype_tags
        else:
            ca_tags = db.samples.get_condition_applications(tag=sample_tag, attribute_tags=requested_attribute_tags, group_by_attribute=True)
            if genotype_exists:
                genotype_tags = db.samples.get_sample_genotype(tag = sample_tag)
                ri["att_genotype"] = genotype_tags
            for ca_tag in ca_tags:
                ri[ca_tag.attribute_tag] = ca_tag.condition_application_tags
        r.append(ri)
        
    df = pd.DataFrame.from_dict(r)
    if return_unique:
        attribute_tags = [col for col in df.columns if col != "tag"] #tag = sample_tag
        r = OrderedDict() 
        for attribute_tag in attribute_tags:
            unique_cas = OrderedDict()

            for ca_tag in df[attribute_tag].str.join(";").values:
                unique_cas[ca_tag] = None

            unique_cas = list(unique_cas.keys())
            r[attribute_tag] = [ca_tag.split(";") for ca_tag in unique_cas]
        return r 
    
    return df.to_dict(orient="records")
    
    
    
@router.get("/{submission_tag}/samples/ca/attributes")
def get_submission_sample_condition_application_attributes(submission_tag: str, include_genotypes : bool = True, user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List[str]:
    "Return the condition application attributes for samples of a given submission."
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    sample_tags = db.submissions.get_samples(tag = submission_tag)  #ensure samples are loaded
    if len(sample_tags) == 0:
        raise HTTPException(status_code=404, detail="No samples found for this submission.")
    ca_df = db.samples.get_condition_applications_by_sample_for_submission(submission_tag=submission_tag, join=None, pivot=False, sort_ca_tags=True, return_sample_index=False)
    attribute_tags = []
    if not ca_df.empty:
        attribute_tags = ca_df["attribute_tag"].dropna().unique().tolist()
    if include_genotypes and db.submissions.has_genotypes(tag = submission_tag):
        attribute_tags = ["att_genotype"] + attribute_tags
    return attribute_tags


@router.get("/{submission_tag}/ca/data")
def get_ca_tree_for_submission(submission_tag: str, user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List:
    """
    Get the condition application tree data for a given submission.
    """
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    ca_tags = db.submissions.get_conditions_applications(tag=submission_tag)

    result = []
    for ca_tag in ca_tags:
        tree = db.condition_applications.get_tree(tag=ca_tag)
        if tree:
            result.append(transform_for_ui(tree[0], ca_id=submission_tag))
    #merge the siblings together - since the ca are stored separately in the database, but they are merged together for the UI. This way we avoid storing the same condition application multiple times in the database, but we can still display them together in the UI.
    return merge_siblings(result) 



# @router.post("/{submission_tag}/ca/update")
# def update_submission_condition_applications( submission_tag: str, selected_traits: List[AttributeTree],  user: UserModel = Depends(get_user_from_token)
# ) -> bool:
#     if not db.submissions.exists(tag=submission_tag): raise tag_not_found
#     return db.submissions.edit_condition_application(
#         tag=submission_tag,
#         attribute_trees=selected_traits
#     )


@router.post("/{submission_tag}/ca/update")
def update_submission_condition_applications(
    background_tasks: BackgroundTasks,
    submission_tag: str,
    selected_traits: List[AttributeTree],
    user: UserModel = Depends(is_creator_of_submission_or_curator), db : DatabaseABC = Depends(get_db)) -> bool:
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    try:
        selected_traits = validate_attribute_trees(
            get_parents=db.attributes.get_parents,
            attribute_trees=selected_traits,
        )
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    ok = db.submissions.edit_condition_applications(
        tag=submission_tag,
        attribute_trees=selected_traits
    )
    if ok:
        try:
            submission_title = db.submissions.get_title(tag=submission_tag)
        except Exception:
            submission_title = None
        notify_subscribers(background_tasks=background_tasks,
                           db=db,
                           event=NotificationEventsEnum.SAMPLE_CONDITION_APPLICATIONS_CHANGE,
                           context={"title": submission_title or "",
                                    "tag": submission_tag,
                                    "url": f"{get_general_settings().url}submissions/{submission_tag}"})
    return ok