from fastapi import APIRouter, Depends, HTTPException
from lib.database.Database import get_db
from lib.database.abstract.Database import DatabaseABC
from typing import List, Optional, Literal
import pandas as pd 
from typing import Dict 
from config.models.user import UserModel
from config.models.attributes import AttributeEditModel, AttributeModel, InsertTraitModel, UpdateTraitModel
from config.enums.states import SubmissionStatesEnums, coerce_state_tag

from services.users import get_user_from_token, is_user_at_least_group_curator
from services.submission import check_submission_access
from services.tags import normalize_tag_text


from config.models.attributes import AttributeModel, AttributeResponseModel, AttributeValueModel, AttributeTreeNode, AttributeTraitResponseModel, AttributeTraitTagResponseModel, TraitResponseModel, AttributeInsertModel
from config.models.parameter import APIParamString



router = APIRouter(dependencies=[Depends(get_user_from_token)],
    prefix="/api/attributes",
    tags=["Attributes"]
    )



@router.post("")
def insert_attribute(attribute : AttributeInsertModel, user : UserModel = Depends(is_user_at_least_group_curator), db : DatabaseABC = Depends(get_db)) -> bool:
    "Inserts a new attribute into the database. Returns True if successful, False otherwise."
    attribute_tag = "att_" + normalize_tag_text(attribute.text)
    if db.attributes.exists(tag = attribute_tag):
        raise HTTPException(status_code=500, detail = "An attribute with the same tag exists already. Alter the text and check if the attribute is not already present before proceeding.")
    if len(attribute_tag) > 35:
        raise HTTPException(status_code=500, detail = "The attribute tag is too long. Please use a shorter text for the attribute.")
    if len(attribute_tag) <= 4:
        raise HTTPException(status_code=500, detail = "The attribute tag is too short. Please use a longer text for the attribute. Note that the attribute tag is generated from the text by replacing spaces with underscores and adding the prefix 'att_'. Non utf-8 characters are removed. The attribute tag must be at least 5 characters long.")

    try:
        ok = db.attributes.insert(tag=attribute_tag, 
                                  text=attribute.text, 
                                  priority=attribute.priority, 
                                  min_state=attribute.min_state, 
                                  abbr=attribute.abbr, 
                                  allow_input=attribute.allow_input, 
                                  placeholder=attribute.placeholder,
                                  group_tags=attribute.group_tags, 
                                  parents=attribute.parents,
                                  children=attribute.children, 
                                  required_trait_tags=attribute.required_trait_tags)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if ok:
        for t in attribute.traits:
            #tag is created in here
            value = normalize_tag_text(t.text)
            if value == "":
                raise HTTPException(status_code=500, detail = f"The trait text '{t.text}' does not yield a valid trait tag. Please use a more descriptive text.")
            trait = InsertTraitModel(
                attribute_tag=attribute_tag,
                text = t.text, 
                value = value,
                description=t.description,
                priority=t.priority
            )
            try:
                ok = db.attributes.insert_trait(trait)
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))
    else:
        raise HTTPException(status_code=500, detail = "Failed to insert attribute. Check if the attribute is not already present before proceeding. The traits were not inserted. If the attribute was inserted, you can delete it and try again.")
    return ok



@router.patch("/{attribute_tag}") 
def update_attribute(attribute_tag : str, attribute : AttributeEditModel, user : UserModel = Depends(is_user_at_least_group_curator), db : DatabaseABC = Depends(get_db)) -> bool:
    "Updates existing attribute in the database. Returns True if successful, False otherwise."

    if not db.attributes.exists(tag = attribute_tag):
        raise HTTPException(status_code=404, detail = "Attribute not found.")
    try:
        ok = db.attributes.update(tag=attribute_tag,
                                  text=attribute.text, 
                                  priority=attribute.priority, 
                                  min_state=attribute.min_state, 
                                  abbr=attribute.abbr, 
                                  allow_input=attribute.allow_input, 
                                  placeholder=attribute.placeholder,
                                  group_tags=attribute.group_tags, 
                                  parents=attribute.parents,
                                  children=attribute.children, 
                                  required_trait_tags=attribute.required_trait_tags)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return ok


@router.get("/q")
def get_attributes(
    search_string: Optional[str] = None,
    min_state: Optional[int] = None,
    attribute_groups: Optional[str] = None,  # Accept any string, handle parsing below
    include_traits: bool = True,
    include_parent_paths: bool = False,
    limit: int = 20,
    attribute_tags : Optional[str] = None,
    group_by : Optional[Literal["attribute_group","min_state"]] = None,
    allow_input : Optional[bool] = None,
    user: UserModel = Depends(get_user_from_token)
, db : DatabaseABC = Depends(get_db)) -> List[AttributeTraitTagResponseModel] | List[str] | Dict[str, List[str]]:
    """
    Returns the stored attribute and traits.
    Allows multiple attribute groups separated by ';'.
    When include_parent_paths is true, each returned attribute additionally
    carries its ordered ancestor chain (parent_tags, root first).
    """

    if attribute_groups is not None:
        attribute_groups = APIParamString(param = attribute_groups).param
    if min_state is not None:
        # accept both the current state scale (tags spaced by 10) and old scale values
        # (e.g. cached attribute min states) instead of failing with a 422
        try:
            min_state = coerce_state_tag(min_state)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    result = _get_attributes_unfiltered(
        search_string=search_string, min_state=min_state, attribute_groups=attribute_groups,
        include_traits=include_traits, include_parent_paths=include_parent_paths,
        limit=limit, attribute_tags=attribute_tags, group_by=group_by, db=db)
    if allow_input is None or result is None:
        return result

    # filter by the allow_input flag of the attributes
    if include_traits:
        return [attribute for attribute in result if bool(getattr(attribute, "allow_input", None)) == allow_input]
    if isinstance(result, list):
        return [tag for tag in result if db.attributes.allow_input(tag=tag) == allow_input]
    return {group: [tag for tag in group_tags if db.attributes.allow_input(tag=tag) == allow_input]
            for group, group_tags in result.items()}


def _get_attributes_unfiltered(search_string, min_state, attribute_groups, include_traits,
                               include_parent_paths, limit, attribute_tags, group_by, db):
    "The attribute query without the allow_input filter."
        
    if include_traits:
            return db.attributes.find_attributes_and_traits(
                search_string=search_string,
                min_state=min_state,
                limit=limit,
                attribute_groups=attribute_groups,
                attribute_tags=APIParamString(param=attribute_tags).param, 
                include_parent_paths=include_parent_paths
            )
        
    if search_string is not None and isinstance(search_string, str) and len(search_string) > 0:
        
            return db.attributes.find_attribute(
                search_string,
                attribute_groups=attribute_groups,
                limit=limit,
                min_state=min_state,
                group_by=group_by
            )
    #return all attributes 
    return db.attributes.get(
        limit=limit,
        attribute_groups=attribute_groups,
        min_state=min_state,
        group_by=group_by
    )


# @router.get("/hierarchy")
# def get_attribute_hierarchy(tags : str, submission_tag  : str,  user : UserModel = Depends(get_user_from_token)) -> List[AttributeTreeNode]:
#     ""
#     attribute_hierarchy = db.attributes.get_attribute_hierarchy(tags=APIParamString(param=tags).param, submission_tag = submission_tag)
#     return attribute_hierarchy

@router.get("/groups", summary="Returns the attribute group tags present in the database.")
def get_attribute_groups(limit : int = None, db : DatabaseABC = Depends(get_db)) -> List[str]:
    """
    Returns the attribute group tags present in the database.
    """
    return db.attributes.get_attribute_group_tags(limit=limit)



#change to a more userfull endpoint (pool with datasetattributes )
@router.get("/mandatory")
def get_mandatory_attributes(state : SubmissionStatesEnums = SubmissionStatesEnums.SUBMITTED, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List[AttributeModel]:
    """Returns the mandatory attributes for a submissions. E.g. the attributes that must be 
    defined by the user.


    Parameters
    ----------
    state : SubmissionStatesEnum
        Mandatory attributes for the given state are returned.
    user : UserModel, optional
        _description_, by default Depends(get_user_from_token)

    Returns
    -------
    List[AttributeModel]
        _description_
    """
    return db.attributes.get_mandatory_attributes(state)


@router.get("/count", summary="Returns the number of attributes in the database.")
def get_attribute_count(user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> int:
    """Returns the number of attributes in the database.

    Parameters
    ----------
    user : UserModel, optional
        The user making the request, by default Depends(get_user_from_token)

    Returns
    -------
    int
        The number of attributes in the database.
    """
    return db.attributes.count()

@router.get("/dataset")
def get_dataset_attributes(user : UserModel = Depends(get_user_from_token), min_state : Optional[SubmissionStatesEnums] = None, db : DatabaseABC = Depends(get_db)) -> List[AttributeModel]:
    """Returns the dataset attributes (e.g. allow_for_dataset = True)

    Parameters
    ----------
    user : UserModel, optional
        _description_, by default Depends(get_user_from_token)
    min_state : Optional[SubmissionStatesEnums], optional
        _description_, by default None

    Returns
    -------
    List[AttributeModel]
        _description_
    """
    return db.attributes.get_dataset_attributes(min_state=min_state)


@router.get("/export", summary="Exports all attributes and traits for seeding a new MitoCube instance.")
def export_attributes(user: UserModel = Depends(is_user_at_least_group_curator), db : DatabaseABC = Depends(get_db)) -> dict:
    "Exports all attributes and traits in the format used by the DB seed script."
    return db.attributes.export_attributes_and_traits()

@router.get("/{attribute_tag}/traits/export")
def export_attribute_traits(attribute_tag: str, user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List[dict]:
    "Exports all traits for a single attribute."
    if not db.attributes.exists(tag=attribute_tag):
        raise HTTPException(status_code=404, detail="Tag not associated with an attribute")
    return db.attributes.export_traits_by_attribute_tag(tag=attribute_tag)


@router.get("/values")
def get_attribute_values_by_tag(tag : str, db : DatabaseABC = Depends(get_db)) -> List[AttributeValueModel]:
    "Returns the attribute values"
    r = db.attributes.values(tags = [tag])
    return r 


@router.get("/groups/{group_tag}")
def get_attribute_tags_by_group(group_tag : str, min_state : SubmissionStatesEnums = None, limit : int = None, db : DatabaseABC = Depends(get_db)) -> List[str]:
    """Returns the attribute tags associated with a specific group."""
    return db.attributes.find_attribute(attribute_groups=APIParamString(param=group_tag).param, min_state = min_state, limit=limit)


@router.get("/{attribute_tag}")
def get_attribute_by_tag(attribute_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> AttributeResponseModel:
    "Returns a single attribute by its tag"     
    attribute = db.attributes.attribute(tag=attribute_tag)
    return attribute


@router.get("/{attribute_tag}/abbr")
def get_attribute_abbr(attribute_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> str:
    "Returns the abbreviation of a single attribute by its tag"     
    attribute_abbr = db.attributes.get_abbr(tag=attribute_tag)
    if isinstance(attribute_abbr, str) and len(attribute_abbr) > 0:
        return attribute_abbr
    return ""

@router.get("/{attribute_tag}/required_traits")
def get_attribute_required_traits(attribute_tag : str, db : DatabaseABC = Depends(get_db)) -> List[str]:
    "Returns the list of required traits for an attribute by its tag"
    return db.attributes.get_required_traits(tag=attribute_tag)

@router.get("/{attribute_tag}/required_traits/owners")
def get_attribute_required_trait_owners(attribute_tag : str, db : DatabaseABC = Depends(get_db)) -> Dict[str, List[str]]:
    "Returns for each required trait of the attribute the attribute tags that own the trait (resolved via HAS_TRAIT from the unique trait tag). Maps trait_tag -> owner attribute tags."
    return db.attributes.get_required_trait_owner_map(tag=attribute_tag)

@router.get("/traits/q")
def query_trait(search_string : str, attribute_tag : str = None, limit : int = 50, db : DatabaseABC = Depends(get_db)) -> List[str]:
    "Queries the trait database and returns the tags that match the search string."
    if search_string == "": return db.attributes.get_trait_tags(tag = attribute_tag, limit=limit) 
    return db.attributes.find_trait(search_string=search_string, attribute_tag=attribute_tag, limit=limit)



@router.get("/traits/{trait_tag}")
def get_trait(trait_tag : str, include_input : bool = False, submission_tag : str = None, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> TraitResponseModel:
    "Return the specific trait"
    if submission_tag is not None:
        check_submission_access(submission_tag = submission_tag, user = user, db = db)
    if db.attributes.exists(trait=trait_tag):
        return db.attributes.trait(trait_tag = trait_tag)
    
    raise HTTPException(status_code=404,detail="Tag not associated with a trait")

@router.get("/traits/{trait_tag}/text")
def get_trait_text(trait_tag : str, db : DatabaseABC = Depends(get_db)) -> str:
    "Returns the text associated with a trait tag"
    if not db.attributes.exists(trait=trait_tag):
        raise HTTPException(status_code=404, detail="Trait not found")
    trait_text = db.attributes.get_trait_text(tag = trait_tag)
    if trait_text is None:
        raise HTTPException(status_code=404, detail="Trait text not found")
    return trait_text


@router.get("/{attribute_tag}/traits") 
def get_all_traits_for_attribute_tag(attribute_tag : str, limit : int = None, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List[str]:
    "Returns all trait tags associated with an attribute"
    if not db.attributes.exists(tag = attribute_tag): 
        raise HTTPException(status_code=404,detail="Tag not associated with an attribute")
    
    return db.attributes.get_trait_tags(tag = attribute_tag, limit=limit)

@router.get("/{attribute_tag}/traits/count") 
def get_all_traits_count_for_attribute_tag(attribute_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> int:
    "Returns the count of all trait tags associated with an attribute"
    if not db.attributes.exists(tag = attribute_tag): 
        raise HTTPException(status_code=404,detail="Tag not associated with an attribute")

    return db.attributes.count_traits(tag = attribute_tag)

@router.get("/{attribute_tag}/children")
def get_attribute_children(attribute_tag : str, db : DatabaseABC = Depends(get_db)) -> List[str]:
    "Returns the list of children of an attribute by its tag"
    
    if not db.attributes.exists(tag = attribute_tag): 
        raise HTTPException(status_code=404,detail="Tag not associated with a trait/attribute value")
    
    return db.attributes.get_children(tag = attribute_tag)


@router.get("/{attribute_tag}/groups")
def get_attribute_groups(attribute_tag : str, db : DatabaseABC = Depends(get_db)) -> List[str]:
    "Returns the list of groups of an attribute by its tag"
    
    if not db.attributes.exists(tag = attribute_tag): 
        raise HTTPException(status_code=404,detail="Tag not associated with a trait/attribute value")
    
    return db.attributes.get_groups(tag = attribute_tag)

@router.get("/{attribute_tag}/parents")
def get_attribute_parents(attribute_tag: str, user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List[str]:
    return db.attributes.get_parents(tag=attribute_tag)


@router.get("/{attribute_tag}/ancestors")
def get_attribute_ancestors(attribute_tag: str, user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List[str]:
    "Returns all ancestor attribute tags of an attribute, closest parent first"
    return db.attributes.get_ancestors(tag=attribute_tag)

@router.get("/{attribute_tag}/min_state")
def get_min_state_for_attribute(attribute_tag : str, db : DatabaseABC = Depends(get_db)) -> SubmissionStatesEnums:
    """Returns the minimum state for an attribute.

    Parameters
    ----------
    attribute_tag : str
        The tag of the attribute.

    Returns
    -------
    SubmissionStatesEnums
        The minimum state for the attribute.
    """
    
    if not db.attributes.exists(tag = attribute_tag): 
        raise HTTPException(status_code=404,detail="Tag not associated with an attribute")
    
    return db.attributes.get_min_state(tag = attribute_tag)


@router.get("/{attribute_tag}/priority")
def get_priority_for_attribute(attribute_tag : str, db : DatabaseABC = Depends(get_db)) -> int:
    """Returns the priority for an attribute.

    Parameters
    ----------
    attribute_tag : str
        The tag of the attribute.

    Returns
    -------
    int
        The priority for the attribute.
    """
    
    if not db.attributes.exists(tag = attribute_tag): 
        raise HTTPException(status_code=404,detail="Tag not associated with an attribute")

    return db.attributes.get_priority(tag = attribute_tag)
    
    
@router.post("/{attribute_tag}/traits")
def add_trait_to_attribute( attribute_tag: str, trait: InsertTraitModel, user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)):
    "Adds a trait to an attribute."
    
    trait = InsertTraitModel( attribute_tag=attribute_tag,
                              value=normalize_tag_text(trait.value),
                              text=trait.text,
                              description=trait.description,
                              priority=trait.priority,
                            )

    if trait.value == "":
        raise HTTPException(
            status_code=400,
            detail="The trait value yields an empty trait tag. Please use letters/words (e.g. 'perc' instead of '%').",
        )

    if db.attributes.exists(tag=attribute_tag, trait=trait.tag):
        raise HTTPException(
            status_code=409,
            detail="A trait with the same tag exists already for this attribute.",
        )

    db.attributes.insert_trait(trait=trait)
    return {"tag": trait.tag}

@router.patch("/{attribute_tag}/traits/{trait_tag}")
def update_trait (attribute_tag: str, trait_tag: str, updates: UpdateTraitModel, user: UserModel = Depends(is_user_at_least_group_curator), db : DatabaseABC = Depends(get_db)):
    "Updates a trait's text, description, and/or priority."
    if not db.attributes.exists(tag=attribute_tag, trait=trait_tag):
        raise HTTPException(
            status_code=404,
            detail="Trait not found for this attribute.",
        )

    try:
        db.attributes.update_trait(trait_tag=trait_tag, trait=updates)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return {"tag": trait_tag}


@router.delete("/{attribute_tag}/traits/{trait_tag}")
def delete_trait( attribute_tag: str, trait_tag: str, user: UserModel = Depends(is_user_at_least_group_curator), db : DatabaseABC = Depends(get_db)):
    "Deletes a trait if it is not connected to any ConditionApplication."
    try:
        db.attributes.delete_trait(trait_tag=trait_tag)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return {"tag": trait_tag, "deleted": True}