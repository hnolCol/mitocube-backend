
from fastapi import APIRouter, Depends, BackgroundTasks, HTTPException, Query
from lib.database.Database import get_db
from lib.database.abstract.Database import DatabaseABC
from typing import List, Annotated, Literal, Dict, Optional
from collections import OrderedDict
import pandas as pd 


from lib.data.runs.runs import RunListCreator



from config.settings.general import get_general_settings
from config.settings.db import get_db_settings
from config.settings.metatexts import MetaTexts
from config.settings.email import get_email_settings

from config.enums.states import SubmissionStatesEnums
from lib.database.abstract.States import SUBMISSION_STATES
from services.states import coerce_state_tag
from config.models.parameter import APIParamString, APIParamInt
from config.models.news.news import NewsModel, NewsInsertModel

from config.exceptions.HTTPExceptions import tag_not_found, user_role_too_low, user_not_found

from config.models.submissions.submissions import NewSubmissionModel,  DatasetAttributesResponse
from config.models.user import UserModel, PublicUser
from config.models.submissions.metatexts import MetaTextSubmissionResponse
from config.models.submissions.submissions import SubmissionIDResponse, SubmissionCountResponse, SimilarSubmissionsResponse, SimilarSubmissionModel, SimilarSubmissionMatchedModel
from config.models.submissions.states import StateChangeModel
from config.models.submissions.timeline import TimeLineEntryModel, TimeLineModel
from config.models.timeline import TimelineInputModel
from config.models.submissions.runs import RunListRequestPropsModel, RunListResponseModel, QCRunSpecModel
from config.models.performance import QCStandardResponseModel



from services.users import get_user_from_token, is_user_at_least_curator, is_user_admin, is_creator_of_submission_or_curator, is_creator_of_submission_or_global_curator, is_collaboration_manager_of_submission, is_curator_or_scoped_group_curator
from services.submission import check_submission_access


from services.mail import send_email_in_background


EMAIL_SETTINGS = get_email_settings()
GENERAL_SETTINGS = get_general_settings()
DB_SETTINGS = get_db_settings()


router = APIRouter(dependencies=[Depends(get_user_from_token)],
    prefix="/api",
    tags=["Submission"],
    )


@router.get("/submissions/tag",
    summary = "Returns a unique tag for a new submission.",
    response_model = SubmissionIDResponse)
def get_submission_tag(user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)):
    """
    A unique id that cannot be changed for a project/data/submission.
    TODO Check if its really unique ;) dummy func. 
    """
    tag = db.submissions.get_unique_tag()
    return SubmissionIDResponse(tag = tag)   


@router.get("/submissions/similar",
    summary = "Returns the submissions that are most similar to a given submission.",
    response_model = SimilarSubmissionsResponse)
def get_similar_submissions(tag : str,
                            limit : int = 5,
                            include_sample_ca : bool = False,
                            classify_access : bool = False,
                            user : UserModel = Depends(get_user_from_token),
                            db : DatabaseABC = Depends(get_db)) -> SimilarSubmissionsResponse:
    """
    Returns the submissions that are most similar to the given submission.

    Similarity is based on the overlap of the genotypes of the submissions'
    samples and of their condition applications. The score is the Jaccard index
    over the union of both sets. The shared genotypes, condition applications
    and traits are returned for each similar submission so it is transparent
    what actually matched.

    Parameters
    ----------
    tag : str
        The tag of the submission to find similar submissions for.
    limit : int, optional
        The maximum number of similar submissions to return, by default 5
    include_sample_ca : bool, optional
        If True, condition applications of the submissions' samples are
        considered in addition to the ones of the submissions themselves,
        by default False
    classify_access : bool, optional
        If True, the restriction of candidates to the user's scope is
        dropped and every similar submission is returned with an access
        classification ('own_group', 'scope' or 'no_access') instead, by
        default False

    Returns
    -------
    SimilarSubmissionsResponse
        The list of similar submissions with their scores and matched
        elements, ordered by descending score. If classify_access is True,
        each submission also carries an access classification ('own_group',
        'scope' or 'no_access').
    """
    check_submission_access(submission_tag = tag, user = user, db = db)
    similar = db.submission_filter.find_similar(tag = tag,
                                                current_user_tag = user.tag,
                                                limit = limit,
                                                include_sample_ca = include_sample_ca,
                                                classify_access = classify_access)
    return SimilarSubmissionsResponse(
        submission_tag = tag,
        similar = [
            SimilarSubmissionModel(
                submission_tag = s["submission_tag"],
                access = s.get("access"),
                score = s["score"],
                matched = SimilarSubmissionMatchedModel(
                    genotypes = s["genotypes"],
                    condition_applications = s["condition_applications"],
                    traits = s["traits"],
                ),
            )
            for s in similar
        ]
    )

@router.get("/submissions/q")
def get_submission_by_query(state : str|int = None,
                            min_state : int = None,
                            sample_state : int = None,
                            search_string : str = None,
                            trait_tags : str = None, 
                            attribute_tag : str = None, 
                            ca_tags : str = None,
                            genotype_tag : str = None, 
                            protein_tags: str = None,
                            user_tags : str = None,
                            consortium_tags : str = None,
                            research_group_tags : str = None,
                            user_role : Literal["creator", "collaborator", "any"] = "any",  
                            include_sample_ca : bool = False,
                            ca_search_string : str = None,
                            limit : int = 20, 
                            ordered : bool = True,
                            sort_order : Literal["asc", "desc"] = "desc",
                            sort_by_views : bool = False,
                            sort_by_state_duration : bool = False,
                            sort_by_samples : bool = False,
                            group_by_state : bool = True,
                            group_by_user : bool = False,
                            group_by_research_group : bool = False,
                            group_by_date : bool = False,
                            user : UserModel = Depends(get_user_from_token)
, db : DatabaseABC = Depends(get_db)) -> List[str]| Dict[str|int, List[str]]: 
    """Returns the submissions that match a given filter. 

    Parameters
    ----------
    state : str | int, optional
        _description_, by default None
    min_state : int, optional
        If given, only submissions whose latest state is greater than or equal to this state
        are returned (e.g. min_state=5 returns ACTIVE and PUBLISHED submissions), by default None
    query : Annotated[str  |  None, Query, optional
        _description_, by default 1)]=None
    feature_key : str, optional
        _description_, by default None
    trait_tags : str, optional
        _description_, by default None
    attribute_tag : str, optional
        _description_, by default None
    genotype_tag : str, optional
        _description_, by default None
    user_tag : str, optional
        _description_, by default None
    limit : int, optional
        _description_, by default 50
    ordered : bool, optional
        _description_, by default True
    group_by_state : bool, optional
        groups the submission tags by state, by default True
    user : UserModel, optional
        _description_, by default Depends(get_user_from_token)

    Returns
    -------
    List of submission tags that match the filtering. 
    
    # SubmissionQueryResponse
    #     Summarizes the result with the following keys:
    #         - 'submission' (List[Dict]) : Minimal information about a submission.
    #         - 'tags' (List[str]) : List of submission tags 
    #         - 'query_count' : The number of submissions that match the filtering ignoring
    #         the provided limit.
    #         - 'total_count' (int) : The number of all submissions in the dataset. 
    """

    requested_limit = limit 
    if sort_by_views or sort_by_state_duration or sort_by_samples: 
        #get all tags then sort by views or state duration
        ordered = False 
        limit = None 
        
    tags = db.submission_filter.find_v2(
            current_user_tag=user.tag,
            search_string = search_string,
            state = APIParamInt(param = state).param,
            min_state = min_state,
            attribute_tag=APIParamString(param=attribute_tag).param,
            trait_tags=APIParamString(param=trait_tags).param,
            ca_tags=APIParamString(param=ca_tags).param,
            user_tags=APIParamString(param=user_tags).param,
            user_role=user_role,   
            genotype_tag = APIParamString(param=genotype_tag).param,
            consortium_tags = APIParamString(param=consortium_tags).param,
            research_group_tags = APIParamString(param=research_group_tags).param,
            include_sample_ca = include_sample_ca,
            ca_search_string = ca_search_string,
            protein_tags = APIParamString(param=protein_tags).param,
            sample_state = sample_state,
            ordered = ordered,
            sort_order = sort_order,
            limit = limit
            )
    if len(tags) == 0 and any([group_by_date,group_by_state,group_by_user,group_by_research_group]):
        return {}
    
    if sort_by_state_duration:
        #sort by the time the submissions have been in their current state
        tags = db.submission_filter.sort_by_state_duration(tags = tags, limit = requested_limit)
    elif sort_by_views:
        #sort by views
        tags = db.submission_filter.sort_by_views(tags = tags)
    elif sort_by_samples:
        #sort by the number of samples
        tags = db.submission_filter.sort_by_samples(tags = tags, limit = requested_limit)

    if group_by_state:
        #group by state
        tags = db.submission_filter.group_by_state(tags = tags)
    elif group_by_user:
        #group by user
        tags = db.submission_filter.group_by_user(tags = tags)
    elif group_by_research_group:
        #group by research group
        tags = db.submission_filter.group_by_research_group(tags = tags)
    elif group_by_date:
        #group by date
        tags = db.submission_filter.group_by_date(tags = tags)
    return tags 


# @router.patch("/submissions/{submission_label}/metatext", summary="Update the metatext of a submission.")
# def post_meta_text(submission_label : str, metatext : Dict[str,str], user : UserModel = Depends(get_user_from_token)):
        
#     db = MCDatabase.getDatabase()
#     dataset = get_dataset_from_database(db,submission_label)
#     metadata = dataset.getMetaJson()
#     if user.role < UserRolesEnum.CURATOR and metadata.user_label != user.label:
#         raise HTTPException(status_code=403,detail="Metatext can only be modified by the owner or a user that is at least curator.")
#     #TO DO should be in the DEPENDS model 
#     metadata = metadata.model_dump()
#     metadata["modified_on"] = time.time()
#     metadata = add_timeline_entry_to_metadata(metadata, TimeLineEntryModel(id = 1, user_label=user.label, comment="Metatext updated.", state = metadata["state"]))
#     metadata["metatext"] = metatext
#     update_submission = DatasetSubmissionModel(**metadata)
#     dataset.write_json(update_submission, update = True)/s
#     return True 
    


@router.get("/submissions/trending", summary="Returns the trending submissions based on the view score.", response_model=List[str])
def get_trending_submissions(limit : int, user = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)): 
    """Returns the trending submissions based on the view score.

    Parameters
    ----------
    limit : int
        The maximum number of trending submissions to return.
    user : UserModel, optional
        The user making the request, by default Depends(get_user_from_token)

    Returns
    -------
    List[str]
        A list of submission tags ordered by their view score in descending order.
    """
    
    scope = db.submission_filter.get_user_submission_scope_tags(user_tag = user.tag)
    if scope is not None and len(scope) == 0:
        return []
    return db.submission_filter.get_trending(tags = scope, limit = limit)


@router.get("/submissions/{submission_tag}/exists")
def check_submission_exists(submission_tag: str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> bool:
    "Checks if a submission exists by its tag."
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    return db.submissions.exists(tag=submission_tag)    

@router.get("/submissions/{submission_tag}/genotypes/exists")
def check_submission_genotypes_exists(submission_tag: str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> bool:
    "Checks if genotypes are associated with a submission by its tag."
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    return db.submissions.has_genotypes(tag=submission_tag)


@router.get("/submissions/{submission_tag}/title")
def get_metatext_by_tag(submission_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> str:
    "Returns the submission title by its tag."
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    return db.submissions.get_title(tag = submission_tag)

@router.get("/submissions/{submission_tag}/attributes")
def get_submission_attributes(submission_tag: str, user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List[str]:
    "Returns the submission attributes by its tag."
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    return db.submissions.get_attributes(tag = submission_tag)

@router.patch("/submissions/{submission_tag}/title")
def update_submission_title(submission_tag : str, title : str, user : UserModel = Depends(is_creator_of_submission_or_curator), db : DatabaseABC = Depends(get_db)) -> bool:
    "Updates the submission title by its tag."
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    return db.submissions.set_title(tag = submission_tag, title = title)

@router.get("/submissions/{submission_tag}/createdat")
def get_metatext_by_tag(submission_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> float:
    "Returns the submission created at by its tag."
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    return db.submissions.get_created_at(tag = submission_tag)

@router.get("/submissions/{submission_tag}/links")
def get_submission_links(submission_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List[Dict]:
    "Returns the external links of a submission (list of {id, url, comment})."
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    return db.submissions.get_links(tag = submission_tag)

@router.get("/submissions/{submission_tag}/linked_submission")
def get_linked_submission(submission_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> Optional[str]:
    "Returns the tag of the submission this submission is linked to (e.g. a repeated experiment), or null."
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    return db.submissions.get_linked_submission_tag(tag = submission_tag)

@router.get("/submissions/{submission_tag}/metatext")
def get_metatext_by_tag(submission_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List[str]:
    "Returns the metatext tags associated with the given submission"
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    return db.metatexts.find(submission_tag = submission_tag)


@router.get("/submissions/{submission_tag}/metatext/{metatext_tag}")
def get_metatext_by_tag(submission_tag : str, metatext_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)):
    ""
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    print(submission_tag,metatext_tag)
    meta_text = db.meta.get_metatext(tags = APIParamString(param=submission_tag).param, metatext_tag = metatext_tag)
    if len(meta_text) == 0: raise HTTPException(status_code=404, detail="No meta text found.")
    return meta_text.to_dict(orient="records")[0]


@router.get("/submissions/metatext",
            summary="Returns the metatext information that can be used to describe a submission.",
            response_model=MetaTextSubmissionResponse)
def get_meta_text(user : UserModel = Depends(get_user_from_token)):
    """"""
    return MetaTexts().model_dump()


@router.get("/submissions/states", summary="Returns the states enum as well as colors associated with the state.")
def get_states(user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)):
    """"""
    return db.submissions.get_states()

@router.get("/submissions/{submission_tag}/state/history")
def get_submission_state_history(submission_tag: str, user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List[Dict]:
    """Returns the complete state change history for a submission."""
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    return db.submissions.get_state_history(tag=submission_tag)

@router.get("/submissions/{submission_tag}/users")
def get_users_associated_with_submission(submission_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List[str]:
    """Returns all users that are associated with a submission. 

    Parameters
    ----------
    submission_tag : str
        The tag of the submission to get users for.
    user : UserModel, optional
        The user making the request, by default Depends(get_user_from_token)

    Returns
    -------
    List[PublicUser]
        _description_

    Raises
    ------
    user_not_found
        If the user is not found that is interpreted from the token. 
    tag_not_found
        
    """
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    return db.submissions.get_users(tag=submission_tag)


@router.post("/submissions/{submission_tag}/collaborators")
def add_collaborators(submission_tag: str, collaborators: str, replace: bool = True, user: UserModel = Depends(is_creator_of_submission_or_curator), db : DatabaseABC = Depends(get_db)):
    """Adds or replaces the collaborators for a submission.

    Parameters
    ----------
    submission_tag : str
        The submission tag.
    collaborators : str
        user labels of collaborators, for multiple users separate them by a ';'
    replace : bool, optional
        If true, the existing collaborators are replaced, if false, the list is extended, by default True
    user : UserModel, optional
        _description_, by default Depends(get_user_from_token)

    Returns
    -------
    _type_
        _description_
    """
    check_submission_access(submission_tag = submission_tag, user = user, db = db)

    collaborator_tags = APIParamString(param=collaborators).param or []

    if not replace and len(collaborator_tags) == 0:
        raise HTTPException(status_code=400, detail="No collaborator tags provided to add.")

    existing_collaborators = set(user.tag for user in db.users.get_users_by_tags(tags = collaborator_tags))
    for user_tag in collaborator_tags:
        if user_tag not in existing_collaborators:
            raise user_not_found

    ok = db.submissions.set_collaborators(tag=submission_tag, collaborator_tags=collaborator_tags, replace=replace)
    if not ok:
        raise HTTPException(status_code=500, detail="There was an error when updating the collaborators.")
    return True

@router.get("/submissions/{submission_tag}/collaborators", summary="Returns the user tags of the collaborators of the submission.")
def get_collaborators(submission_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List[str]:
    """Returns the user tags of the collaborators of the submission."""
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    return db.submissions.get_collaborator_tags(tag = submission_tag)

@router.get("/submissions/{submission_tag}/viewers", summary="Returns the user tags of the read-only viewers of the submission (granted via explore access requests).")
def get_viewers(submission_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List[str]:
    """Returns the user tags of the read-only viewers of the submission."""
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    return db.submissions.get_viewer_tags(tag = submission_tag)

@router.delete("/submissions/{submission_tag}/collaborators/{user_tag}", summary="Removes the access (collaborator or viewer) of the given user for the submission. Requires the creator of the submission, the head (PI) of the creators research group or a curator.")
def remove_collaborator(submission_tag : str, user_tag : str, user : UserModel = Depends(is_collaboration_manager_of_submission), db : DatabaseABC = Depends(get_db)) -> bool:
    """Removes the access (COLLABORATES or VIEWER edge) of the given user for the submission."""
    if not db.users.exists(tag = user_tag):
        raise user_not_found
    ok = db.submissions.remove_collaborator(tag = submission_tag, user_tag = user_tag)
    if not ok:
        raise HTTPException(status_code=404, detail=f"User with tag {user_tag} is not a collaborator of the submission.")
    return True

@router.get("/submissions/{submission_tag}/owner")
def get_submission_owner(submission_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> str | None:
    """_summary_

    Parameters
    ----------
    submission_tag : str
        The label of the submission the owner should be returned. 
    user : UserModel, optional
        _description_, by default Depends(get_user_from_token)

    Returns
    -------
    PublicUser
        Public user information.

    Raises
    ------
    tag_not_found
       The submission_tag was not found.
    user_not_found
        If the user is not found in the database.
    """
    
    # if not db.submission_exists(tag = submission_tag): raise tag_not_found 
    # user = db.meta.get_owner(dataset_tag=submission_tag)
    # return user 
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    return db.submissions.get_creator(tag = submission_tag)
    

@router.post("/submissions/{submission_tag}/owner")
def change_submission_owner(submission_tag : str, 
                            user_tag : str, 
                            add_prev_user_to_collaborators : bool = False, 
                            user : UserModel = Depends(is_user_admin), db : DatabaseABC = Depends(get_db)):
    """_summary_

    Parameters
    ----------
    submission_tag : str
        The submission tag
    user_tag : str
       The user tag that identifies the user. If the user_tag does not exists, an user_not_found Exception is raise.
    add_prev_user_to_collaborators : bool, optional
        Query parameter that indicated, if the previous user should be added to the collaborators. by default False
    user : UserModel, optional
        The user model that is identified by the user. The minim state of the user must be ADMIN (4), by default Depends(is_user_admin)

    API Endpoint
    ------------
    POST /api/submissions/{submission_tag}/owner.

    Returns
    -------
    bool
        Returns true if no errors occurred.

    Raises
    ------
    tag_not_found
        If the submission label does not exist.
    user_not_found
        If the user is not found in the database.
    user_forbidden
        If the user that is supposed to be the new owner is blocked (not allowed for login)
    """
    
    # if not db.users.exists(tag = user_tag): raise user_not_found 
    # if not db.submission_exists(tag = submission_tag): raise tag_not_found
    # ok = db.meta.update_owner(dataset_tag = submission_tag, user_tag = user_tag)
    # if not ok:
    #     raise HTTPException(status_code=500,detail="There was an error when updating the owner.")
    # return True


    if not db.users.exists(tag = user_tag): raise user_not_found 
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    ok = db.submissions.update_owner(tag=submission_tag, user_tag=user_tag, add_prev_user_to_collaborators=add_prev_user_to_collaborators)
    if not ok:
        raise HTTPException(status_code=500,detail="There was an error when updating the owner.")
    return True

@router.get("/submissions/{submission_tag}/state", response_model=SubmissionStatesEnums)
def get_submission_owner(submission_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)):
    """Returns the state of a submission. 

    Parameters
    ----------
    submission_tag : str
        The tag of the submission the owner should be returned. 

    Returns
    -------
    SubmissionStatesEnums
        The state of the submission

    Raises
    ------
    tag_not_found
       The submission_tag was not found.
    """
    
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    return db.submissions.get_state(tag = submission_tag)

@router.get("/submissions/{submission_tag}/view_score", response_model=float)
def get_submission_view_score(submission_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)):
    """Returns the view score of a submission.

    Parameters
    ----------
    submission_tag : str
        The tag of the submission the views should be returned.

    Returns
    -------
    float
        The view score of the submission.

    Raises
    ------
    tag_not_found
       The submission_tag was not found.
    """
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    return db.submissions.get_view_score(tag = submission_tag)

@router.get("/submissions/{submission_tag}/views")
def get_submission_views(submission_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)):
    """Returns the view count of a submission.

    Parameters
    ----------
    submission_tag : str
        The tag of the submission the views should be returned.

    Returns
    -------
    int
        The view count of the submission.

    Raises
    ------
    tag_not_found
       The submission_tag was not found.
    """
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    return db.submissions.get_views(tag = submission_tag)


@router.post("/submissions/{submission_tag}/views")
def insert_submission_view(submission_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)):
    """Inserts a view for a submission.

    Parameters
    ----------
    submission_tag : str
        The tag of the submission to insert a view for.

    Returns
    -------
    bool
        Returns true if the view was successfully inserted.

    Raises
    ------
    tag_not_found
       The submission_tag was not found.
    """
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    db.submissions.insert_view(tag = submission_tag, user_tag = user.tag)
    return True

@router.get("/submissions/count", response_model=Dict[str|int,SubmissionCountResponse])
def get_submissions_by_user_label(tags : str = None, group : Literal["state","user","attribute","attribute_value","feature","genotype","research_group"] = None, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)):
    """Returns the the number submissions by a property. 


    Returns
    -------
    _type_
        _description_

    Raises
    ------
    """
    
    counts = db.submission_filter.get_counts(by = group, 
                                             tags = APIParamString(param=tags).param)
    return counts.to_dict(orient="index")
   



    
@router.post("/submissions", summary="Add submission to the database")
def add_submission(background_task : BackgroundTasks , submission : NewSubmissionModel, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> bool:
    """
    Adds a submission to the database
    """    
    if db.submission_exists(tag = submission.tag):
        raise HTTPException(status_code=409, detail="Submission tag exists already. Use the update function to update the submission or use a different tag (/api/submissions/tag).")
    db.submissions.insert(tag = submission.tag,
                          title = submission.title,
                          user_tag = user.tag,
                          collaborators = submission.collaborators)
    # link to another submission (e.g. a repeated experiment) - the linked submission must be in the user's scope
    if submission.linked_submission_tags:
        for linked_submission_tag in submission.linked_submission_tags:
            if linked_submission_tag == submission.tag:
                continue
            ok = check_submission_access(submission_tag = linked_submission_tag, user = user, db = db, raise_exception = False)
            if ok:
                db.submissions.set_linked_submission(tag = submission.tag, linked_submission_tag = linked_submission_tag, user_tag = user.tag)
    # persist external links (skip empty entries)
    links = [link.model_dump(mode="json") for link in (submission.links or []) if link.url and str(link.url).strip() not in ("", "https://")]
    if len(links) > 0:
        db.submissions.set_links(tag = submission.tag, links = links)
    #set the state to submitted or awaiting samples (samples not yet delivered to the facility)
    initial_state = SubmissionStatesEnums.SUBMITTED if submission.samples_submitted else SubmissionStatesEnums.AWAITING_SAMPLES
    db.submissions.set_state(tag = submission.tag, state = initial_state, user_tag = user.tag)
    #add sequences that are not part of the proteome (e.g. transgenes without a UniProt entry)
    for sequence in submission.sequences:
        db.sequences.add_to_submission(submission_tag = submission.tag, sequence = sequence.sequence, user_tag = user.tag, name = sequence.name) 
    db.submissions.insert_attributes(tag = submission.tag, traits = submission.dataset_attributes) 
    #insert samples and sample conditions (attributes/traits)
    for idx,sample_name in enumerate(submission.sample_names):
            sample_tag = db.samples.insert(submission_tag = submission.tag, sample_name = sample_name, sample_index = idx)
            sample_attributes = submission.samples_attributes[idx] 
            db.samples.insert_condition_application(sample_tag = sample_tag, sample_data = sample_attributes)
            if submission.replicates and idx < len(submission.replicates):
                db.samples.set_replicate(tag=sample_tag, replicate=submission.replicates[idx])
    
            if submission.genotypes and idx < len(submission.genotypes):
                genotype_tags = submission.genotypes[idx] 
                if isinstance(genotype_tags, list):
                    for genotype_tag in genotype_tags: 
                        if db.genotypes.exists(genotype_tag):  
                            db.samples.insert_genotype(
                                sample_tags=[sample_tag],
                                genotype_tag=genotype_tag
                            )
    ## add meta text 
    db.submissions.insert_research_aim(tag = submission.tag, research_aim = submission.research_aim, user_tag = user.tag)
    for title, text in submission.metatext.items():
        if "research_aim" in title.lower():
            continue
        db.metatexts.insert(submission_tag= submission.tag, title = title, text = text, user_tag = user.tag)
    
    try:
    #get features of genotypes ? 
        db.news.insert(NewsInsertModel(user_tag=user.tag,
                                title="New Submission!",
                                content = f"New submission created: {submission.title} by {user.firstname}.", 
                                submission_tags=[submission.tag])) 
    except Exception as e:
        print("Error when inserting news: ", e)
    
    ccs = [db.users.get_user_by_tag(tag = user_tag).email for user_tag in submission.collaborators if db.users.exists(tag = user_tag)]
    send_email_in_background(background_tasks=background_task,
                        subject=f"Submission Complete : {submission.title} ({submission.tag})",
                        email_to=[user.email],
                        cc=ccs,
                        body={
                            "app_name" : GENERAL_SETTINGS.app_name,
                            "first_name" : user.firstname,
                            "title" : submission.title,
                            "tag" : submission.tag,
                            "submission_url" : f"{GENERAL_SETTINGS.url}submissions/{submission.tag}"
                        },
                        template_name=EMAIL_SETTINGS.mail_submission_complete_template)    

    return True

@router.get("/submissions/{submission_tag}/datasetattributes", summary="Returns the dataset attributes of a submission.")
def get_submission_attributes(submission_tag : str,
                              user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> DatasetAttributesResponse:
    
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    dataset_attribute_tags = db.meta.get_dataset_attributes(tag = submission_tag)

    return {'tags' : dataset_attribute_tags, 
            'tag' : submission_tag,
            }

@router.patch("/submissions/{submission_tag}/state/{state_tag}")
def update_submission_state(background_task : BackgroundTasks, 
                          submission_tag : str, 
                          state_tag : int, 
                          user : UserModel = Depends(is_curator_or_scoped_group_curator), db : DatabaseABC = Depends(get_db)) -> bool:
    """
    Updates the state of a submission. The user must be at least curator to update the state.
    Returns the updated version of the complete submission.
    
    Parameters
    ----------
    background_task : BackgroundTasks
        Background task to send an email in the background.
    state_tag : int
        The new state to set.
    submission_tag : str
        The tag of the submission to update.
    user : UserModel, optional
        The user making the request, by default Depends(is_user_at_least_curator)

    Returns
    -------
    bool
        True if the state was updated successfully.
    
    Raises
    ------
    HTTPException
        If the submission with the given tag does not exist or if there is an error during the update.
    """
    
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    state_tag = coerce_state_tag(state_tag)
    new_state = db.states.get_state(kind=SUBMISSION_STATES, state_tag=state_tag)
    if new_state is None:
        raise HTTPException(status_code=404, detail=f"The state {state_tag} was not found.")
    state_name = new_state["name"]

    ok = db.submissions.update_state(tag = submission_tag, new_state = state_tag, user_tag = user.tag)

    if ok:
        submission_title = db.submissions.get_title(tag = submission_tag) # to check if the submission exists and to get the title
        # notify the creator and the manually added collaborators only; read-only viewers
        # (granted via explore access requests) are not informed about state changes
        creator_tag = db.submissions.get_creator(tag = submission_tag)
        notified_user_tags = ([creator_tag] if creator_tag is not None else []) + db.submissions.get_collaborator_tags(tag = submission_tag)
        submission_users = [user for user in db.users.get_users_by_tags(tags = notified_user_tags) if user is not None]
        
        
        if len(submission_users) == 0:
            raise HTTPException(status_code=404, detail="Submission user not found. The state of the submission has been updated, but the user could not be found.")
        user_emails = [user.email] + [user.email for user in submission_users]
        first_names = [user.firstname for user in submission_users]
        
        send_email_in_background(background_tasks=background_task,
                             subject=f"Project {submission_title} ({submission_tag}) state updated.",
                             email_to=user_emails,
                             include_setting_cc=True,
                             body={
                                 "app_name" : GENERAL_SETTINGS.app_name,
                                 "first_name" : ", ".join(first_names),
                                 "state" : state_name,
                                 "title" : submission_title,
                                 "submission_label" : submission_tag,
                                 "submission_url" : f"{GENERAL_SETTINGS.url}submissions/{submission_tag}" #pydanitc HttpUrl (url) returns www.__.com/  
                             },
                             template_name=EMAIL_SETTINGS.mail_project_state_template)
    return ok 

@router.patch("/submissions/{submission_tag}/datasetattributes", summary = "Updates a submissions dataset attributes along with an optional change of state.")
def update_submission(background_task : BackgroundTasks, 
                      submission_tag : str,
                      state : SubmissionStatesEnums, 
                      state_change : StateChangeModel,  
                      dataset_attributes : Dict[str,List[str]], # attribute_tag, List[trait_tag] 
                      dataset_attribute_input : Optional[Dict[str,Dict[str,Dict]]] = None,
                      user : UserModel = Depends(is_curator_or_scoped_group_curator), db : DatabaseABC = Depends(get_db)) -> bool:
    """
    Update datas etattribute along with the state if user is at least curator.
    Returns the updated version of the complete submission.

    TO DO: Add exception handling 
    """
    
    # dataset_attributes = dict([(attribute_tag, [attribute_value.tag for attribute_value in attribute_values]) 
    #                       for attribute_tag, attribute_values in datasetAttributes.datasetAttributeValues.items() ])  
    try:  
        check_submission_access(submission_tag = submission_tag, user = user, db = db)
        
        ok = db.submissions.update_state(tag = submission_tag, new_state = state_change.state, user_tag = user.tag)
        if ok:
            dataset_update_stats = db.meta.update_dataset_attributes(tag = submission_tag, dataset_attributes = dataset_attributes, dataset_attribute_input = dataset_attribute_input)       
        
            db.timeline.insert(TimelineInputModel(content=f"Dataset attributes have been updated by {user.firstname}. {dataset_update_stats['number_deleted_traits']} traits were removed. ({', '.join(dataset_update_stats['deleted_trait_tags'])}). {dataset_update_stats['number_added_traits']} traits were added. ({', '.join(dataset_update_stats['added_trait_tags'])}).", 
                                            submission_tag=submission_tag, 
                                            submission_state=state_change.state,
                                            user_tag=user.tag))
    except Exception as e :
        raise HTTPException(status_code=400, detail=str(e))
    return True


@router.get("/submissions/{submission_tag}/proteomes")
def get_submission_proteomes(submission_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)):
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    proteomes = db.submissions.get_proteomes(tag=submission_tag)
    return proteomes



@router.get("/submissions/{submission_tag}/sampleattributes")
def get_sample_attributes(submission_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)):
    
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    sample_attrs, sample_map = db.meta.get_sample_attributes_and_genotypes(tag = submission_tag) #: Dict[str,Dict[str,List[int]]], pd.DatafRmae
    
    return {"sample_attributes" : sample_attrs, "sample_map" : sample_map }


@router.get("/submissions/{submission_tag}/summary")
def get_submission_summary_string(submission_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> str:
    "Returns a string with dataset and sample attributes"
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    summary_strings = db.submission_summary.get(submission_tag)
    
    return "\n".join(summary_strings)

@router.post("/submissions/{submission_tag}/samples")
def add_submission_samples(submission_tag : str, sample_names : List[str], user : UserModel = Depends(is_creator_of_submission_or_curator), db : DatabaseABC = Depends(get_db)) -> bool:
    "Adds samples to a submission. The sample names are added to the existing samples. Returns true if the samples were added successfully."
    
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    
    existing_samples = db.submissions.get_samples(tag=submission_tag)
    
    sample_names = [sample_name for sample_name in sample_names if sample_name not in existing_samples]
    
    for idx, sample_name in enumerate(sample_names):
        db.samples.insert(submission_tag = submission_tag, sample_name = sample_name, sample_index = len(existing_samples) + idx)
    
    return True



@router.get("/submissions/{submission_tag}/samples")
def get_submission_samples(submission_tag : str, ignore_excluded : bool = False, ignore_lost : bool = False, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List[str]:
    "Returns the samples tags associated with the submission. If ignore_excluded is True, excluded samples are omitted. If ignore_lost is True, lost samples are omitted."
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    sample_tags = db.submissions.get_samples(tag=submission_tag, ignore_excluded=ignore_excluded, ignore_lost=ignore_lost)
    return sample_tags

@router.get("/submissions/{submission_tag}/samplelist")
def get_sample_list_as_tsv(submission_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> str:
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    samples = db.submissions.get_sample_list(tag=submission_tag)
    samples_string = pd.DataFrame.from_dict(samples).sort_values(by="index")
    return samples_string.to_csv(sep="\t", index = None)


@router.get("/submissions/{submission_tag}/samples/full")
def get_submission_samples_full(submission_tag: str, user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)):
    "Returns full sample details including traits and genotypes."
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    
    sample_tags = db.submissions.get_samples(tag=submission_tag)
    samples_by_tag = {}
    for sample_tag in sample_tags:
        sample = db.samples.get(tag=sample_tag)
        if sample is not None:
            samples_by_tag[sample_tag] = sample
    genotypes_by_tag = {}
    if db.submissions.has_genotypes(tag=submission_tag):
        genotypes_df = db.samples.get_genotypes_by_sample_for_submission(submission_tag=submission_tag, join=None, pivot=False, sort_ca_tags=True, return_sample_index=False)
        if not genotypes_df.empty:
            genotypes_by_tag = genotypes_df.groupby(level=0)["condition_tags"].apply(list).to_dict()
    ca_df = db.samples.get_condition_applications_by_sample_for_submission(submission_tag=submission_tag, join=None, pivot=False, sort_ca_tags=True, return_sample_index=False)
    if ca_df.empty:
        ca_df = None
    replicates = db.samples.get_replicates(tags=sample_tags)
    
    ca_tags_by_sample = {}
    if ca_df is not None:
        for sample_tag, attribute_tag, ca_tags in zip(ca_df.index, ca_df["attribute_tag"], ca_df["condition_tags"]):
            flat_ca_tags = ca_tags if isinstance(ca_tags, list) else [ca_tags]
            ca_tags_by_sample.setdefault(sample_tag, {}).setdefault(attribute_tag, []).extend(flat_ca_tags)
    
    tree_cache = {}
    result = []
    for sample_tag in sample_tags:
        sample = samples_by_tag.get(sample_tag)
        genotype = genotypes_by_tag.get(sample_tag)
        attributes = {}
        for attribute_tag, ca_tags in ca_tags_by_sample.get(sample_tag, {}).items():
            trees = []
            for ca_tag in ca_tags:
                if ca_tag not in tree_cache:
                    tree = db.condition_applications.get_tree(tag=ca_tag)
                    tree_cache[ca_tag] = [node.model_dump() for node in tree] if tree else []
                trees.extend(tree_cache[ca_tag])
            attributes[attribute_tag] = trees
        result.append({
            "tag": sample_tag,
            "index": sample.get("index") if sample else None,
            "excluded": sample.get("excluded", False) if sample else False,
            "lost": sample.get("lost", False) if sample else False,
            "genotype": genotype,
            "attributes": attributes,
            "replicate": replicates.get(sample_tag),
        })

    return result


@router.get("/submissions/{submission_tag}/protocols")
def get_submission_protocols(submission_tag: str, user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List[str]:
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    
    protocol_tags = db.protocols.find(submission_tags = [submission_tag])
    return protocol_tags


@router.post("/submissions/{submission_tag}/runlist", response_model=RunListResponseModel, tags=["Runlist"])
def create_submission_runlist(
    submission_tag: str,
    runlist_props: RunListRequestPropsModel,
    user: UserModel = Depends(is_creator_of_submission_or_global_curator)
, db : DatabaseABC = Depends(get_db)):
    check_submission_access(submission_tag = submission_tag, user = user, db = db)

    samples_df = db.samples.get_sample_list(submission_tag=submission_tag)

    if runlist_props.aggregate_on is not None and runlist_props.aggregate_on not in samples_df.columns:
        raise HTTPException(status_code=400, detail="aggregate_on attribute tag not found.")

    if runlist_props.plate_tags:
        if len(runlist_props.plate_tags) != len(runlist_props.free_plate_positions):
            raise HTTPException(status_code=400, detail="Number of plates does not match the well selection.")
        try:
            for plate_tag, positions in zip(runlist_props.plate_tags, runlist_props.free_plate_positions):
                db.plates.check_positions(tag=plate_tag, positions=positions)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    qc_standards = []
    if len(runlist_props.qc_standard_tags) > 0:
        all_standards = {std.tag: std for std in db.qc.get_standards()}
        for std_tag in runlist_props.qc_standard_tags:
            if std_tag not in all_standards:
                raise HTTPException(status_code=404, detail=f"QC standard with tag {std_tag} not found.")
            qc_standards.append(QCRunSpecModel(qc_standard_tag=std_tag, prefix=all_standards[std_tag].prefix))

    try:
        runlist = RunListCreator(
            submission_tag=submission_tag,
            sample_list=samples_df,
            user=user,
            qc_standards=qc_standards,
            **runlist_props.model_dump(exclude={"instrument_tags", "plate_tags", "qc_standard_tags"})
        ).create()
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # the runlist can be measured with multiple instruments (e.g. the LC system and the mass spectrometer)
    runlist.instruments = [
        {"tag": i_tag, "text": db.attributes.get_trait_text(tag=i_tag)}
        for i_tag in dict.fromkeys(runlist_props.instrument_tags)
    ]

    if runlist_props.plate_tags:
        plate_names = {t: db.plates.get(tag=t).name for t in runlist_props.plate_tags}
        for run in runlist.runs:
            run.plate_tag = runlist_props.plate_tags[run.plate_index]
            run.plate_name = plate_names[run.plate_tag]

    rl_tag = db.submissions.insert_runlist(submission_tag=submission_tag, runlist=runlist, user_tag=user.tag)
    runlist.tag = rl_tag  

    # read the runlist back from the database so that the response contains the
    # replicate of the measured sample and the plate links, not only the in-memory runlist
    db_runlist = db.submissions.get_runlist(submission_tag=submission_tag, rl_tag=rl_tag)
    if db_runlist is not None:
        runlist = db_runlist

    return RunListResponseModel(
        **runlist.model_dump(),
        user_email=user.email,
        user_firstname=user.firstname,
        user_lastname=user.lastname,
    )


@router.get("/submissions/{submission_tag}/runlists", response_model=List[RunListResponseModel], tags=["Runlist"]) 
def get_submission_runlists(submission_tag: str, user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)):
    check_submission_access(submission_tag = submission_tag, user = user, db = db)

    runlists = db.submissions.list_runlists(submission_tag=submission_tag)
    responses = []
    for runlist in runlists:
        ru = db.users.get_user_by_tag(tag=runlist.user_tag)
        responses.append(RunListResponseModel(
            **runlist.model_dump(),
            user_email=ru.email if ru else "",
            user_firstname=ru.firstname if ru else "",
            user_lastname=ru.lastname if ru else "",
        ))
    return responses


@router.get("/submissions/{submission_tag}/qc_standards", response_model=List[QCStandardResponseModel], tags=["Runlist", "QCStandards"])
def get_submission_qc_standards(submission_tag: str, user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)):
    """Returns the QC standards associated with the submission: the standards of the QC runs
    of its runlists (Run-[:USES_STANDARD]->QCStandard) and the standards of the QC wells of its
    procedure executions (output wells of the executions its samples were placed in)."""
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    return db.qc.get_standards_of_submission(submission_tag = submission_tag)


@router.get("/submissions/{submission_tag}/runlist/{rl_tag}", response_model=RunListResponseModel, tags=["Runlist"]) 
def get_submission_runlist(submission_tag: str, rl_tag: str, user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)):
    check_submission_access(submission_tag = submission_tag, user = user, db = db)

    runlist = db.submissions.get_runlist(submission_tag=submission_tag, rl_tag=rl_tag)
    if runlist is None:
        raise HTTPException(status_code=404, detail="No runlist found.")

    ru = db.users.get_user_by_tag(tag=runlist.user_tag)
    return RunListResponseModel(
        **runlist.model_dump(),
        user_email=ru.email if ru else "",
        user_firstname=ru.firstname if ru else "",
        user_lastname=ru.lastname if ru else "",
    )


@router.delete("/submissions/{submission_tag}/runlist/{rl_tag}", tags=["Runlist"])  
def delete_submission_runlist(submission_tag: str, rl_tag: str, user: UserModel = Depends(is_creator_of_submission_or_curator), db : DatabaseABC = Depends(get_db)):
    check_submission_access(submission_tag = submission_tag, user = user, db = db)

    ok = db.submissions.delete_runlist(submission_tag=submission_tag, rl_tag=rl_tag)
    if not ok:
        raise HTTPException(status_code=500, detail="Could not delete runlist.")
    return True

@router.get("/submissions/{submission_tag}/check", tags=["Submissions"])
def check_submission(
    submission_tag: str,
    user: UserModel = Depends(get_user_from_token)
, db : DatabaseABC = Depends(get_db)):
    check_submission_access(submission_tag = submission_tag, user = user, db = db)
    state = db.submissions.get_state(tag=submission_tag)
    
    # only attributes that are part of both the mandatory and the dataset group are checked for
    # submissions; other groups (e.g. the storage attributes of the plates) share the mandatory group
    mandatory_tags = db.attributes.get(
        attribute_groups=["mandatory", "dataset"],
        attribute_group_operator="all",
        min_state=state
    )
    ca_defined_attributes = db.submissions.get_defined_attributes(tag=submission_tag)
    
    
    missing_tags = [tag for tag in mandatory_tags if tag not in ca_defined_attributes]
    missing = [{"tag": tag, "text": db.attributes.attribute(tag=tag).text} for tag in missing_tags]

    return {
        "total": len(mandatory_tags),
        "filled": len(mandatory_tags) - len(missing_tags),
        "missing": missing,
        "complete": len(missing_tags) == 0
    }


@router.get("/submissions/q/count")
def get_submission_query_count(
    state : str|int = None,
    min_state : int = None,
    sample_state : int = None,
    search_string : str = None,
    trait_tags : str = None, 
    ca_tags : str = None,
    attribute_tag : str = None, 
    genotype_tag : str = None, 
    user_tags : str = None,
    user_role : Literal["creator", "collaborator", "any"] = "any", 
    protein_tags : str = None,
    consortium_tags : str = None,
    include_sample_ca : bool = False,
    ca_search_string : str = None,
    user : UserModel = Depends(get_user_from_token)
, db : DatabaseABC = Depends(get_db)) -> Dict[str, int]:
    """Returns counts for submission queries.
    
    Returns
    -------
    Dict with:
        - 'query_count': Number matching current filters
        - 'total_count': Total submissions in database
    """
    
    # Total count (all submissions)
    total_count = db.submissions.count()
    
    # Query count (matching filters, no limit)
    query_count = db.submission_filter.count_v2(
        current_user_tag=user.tag,
        search_string = search_string,
        state = APIParamInt(param = state).param,
        min_state = min_state,
        attribute_tag = APIParamString(param=attribute_tag).param,
        trait_tags = APIParamString(param=trait_tags).param,
        ca_tags = APIParamString(param=ca_tags).param,
        user_tags = APIParamString(param=user_tags).param,
        user_role = user_role,  
        genotype_tag = APIParamString(param=genotype_tag).param,
        protein_tags = APIParamString(param=protein_tags).param,
        consortium_tags = APIParamString(param=consortium_tags).param,
        include_sample_ca = include_sample_ca,
        ca_search_string = ca_search_string,
        sample_state = sample_state
    )
    
    return {
        "query_count": query_count,
        "total_count": total_count
    }
    
    


