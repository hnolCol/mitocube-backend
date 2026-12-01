from datetime import datetime
from collections import OrderedDict


from config.exceptions.HTTPExceptions import tag_not_found, submission_tag_not_found, submission_access_forbidden

from config.enums.states import SubmissionStatesEnums
from config.enums.users.roles import UserRolesEnum
from config.models.attributes import AttributeModel, AttributeValueModel
from config.models.annotations.feature import FeatureModel
from config.models.submissions.submissions import NewSubmissionModel
from config.models.submissions.timeline import TimeLineModel, TimeLineEntryModel
from config.models.user import UserModel
from config.models.parameter import APIParamString

from config.enums.units import TimeUnitToSecondsEnum, PrefixEnum

from typing import List, Dict, Literal
import pandas as pd 


def check_submission_access(submission_tag : str, user : UserModel, db = None, raise_exception : bool = True) -> bool:
    """
    Checks if the submission exists and the user has access to it.

    Access is granted if the user is the creator, a collaborator or a member
    of a research group that has access to the submission. Curators and admins
    have access to all submissions.

    Parameters
    ----------
    submission_tag : str
        The tag of the submission to check.
    user : UserModel
        The user to check the access for.
    db : DatabaseABC, optional
        The database to use. If not provided, the global database is used.
    raise_exception : bool, optional
        Whether to raise an exception if access is denied. Defaults to True.

    Returns
    -------
    bool
        True if the submission exists and the user has access.

    Raises
    ------
    HTTPException
        submission_tag_not_found (404) if the submission does not exist.
    HTTPException
        submission_access_forbidden (403) if the submission exists but the user
        does not have access to it.
    """
    if db is None:
        from lib.database.Database import Database
        db = Database.DB()

    if not db.submissions.exists(tag = submission_tag):
        if raise_exception:
            raise submission_tag_not_found
        return False

    if not db.submission_filter.has_user_access(user_tag = user.tag, submission_tag = submission_tag):
        if raise_exception:
            raise submission_access_forbidden
        return False

    return True

def check_submission_write_access(submission_tag : str, user : UserModel, db = None, raise_exception : bool = True) -> bool:
    """
    Checks that the user may modify the submission: the creator, a curator/admin,
    or a group curator whose scope contains the submission. Collaborators and
    viewers (explore access requests) have read-only access and fail this check.

    Parameters
    ----------
    submission_tag : str
        The tag of the submission to check.
    user : UserModel
        The user to check the write access for.
    db : DatabaseABC, optional
        The database to use. If not provided, the global database is used.
    raise_exception : bool, optional
        Whether to raise an exception if write access is denied. Defaults to True.

    Returns
    -------
    bool
        True if the submission exists and the user may modify it.

    Raises
    ------
    HTTPException
        submission_tag_not_found (404) if the submission does not exist.
    HTTPException
        submission_access_forbidden (403) if the user may not modify the submission.
    """
    if db is None:
        from lib.database.Database import Database
        db = Database.DB()

    if not db.submissions.exists(tag = submission_tag):
        if raise_exception:
            raise submission_tag_not_found
        return False

    creator_tag = db.submissions.get_creator(tag = submission_tag)
    if user.tag == creator_tag or user.role >= UserRolesEnum.CURATOR:
        return True
    if user.role == UserRolesEnum.GROUP_CURATOR and db.submission_filter.has_user_access(user_tag = user.tag, submission_tag = submission_tag):
        return True
    if raise_exception:
        raise submission_access_forbidden
    return False


def check_submission_tags_access(submission_tags : str | List[str] | None, user : UserModel, db = None) -> bool:
    """
    Checks if the user has access to all given submissions.

    The tags can be given as a semicolon separated string (as used in the API
    parameters) or as a list. If the parameter is None or empty, the check passes.

    Parameters
    ----------
    submission_tags : str | List[str] | None
        The submission tags to check.
    user : UserModel
        The user to check the access for.
    db : DatabaseABC, optional
        The database to use. If not provided, the global database is used.

    Returns
    -------
    bool
        True if the user has access to all given submissions.

    Raises
    ------
    HTTPException
        submission_tag_not_found (404) if a submission does not exist.
    HTTPException
        submission_access_forbidden (403) if a submission exists but the user
        does not have access to it.
    """
    if submission_tags is None:
        return True

    tags = APIParamString(param = submission_tags).param
    if not tags:
        return True

    for submission_tag in tags:
        check_submission_access(submission_tag = submission_tag, user = user, db = db)

    return True


def add_timeline_entry_to_metadata(metadata : dict, timelineEntry : TimeLineEntryModel):
    """Adds a timeline to the timeline. 
    Importantly, it is required to call .dump_model() before on the metadata

    Parameters
    ----------
    metadata : dict
        _description_
    timelineEntry : TimeLineEntryModel
        _description_
    """
    time_line = metadata["timeline"].copy()
    updated_entries = time_line["entries"] + [timelineEntry.model_dump()]
    time_line["entries"] = updated_entries
    metadata["timeline"] = TimeLineModel(**time_line)
    return metadata

def get_dataset_from_database(db, label : str, force_reload : bool = False):
    """_summary_

    Parameters
    ----------
    db
        The database to get the dataset from.
    label : str
        _description_
    """
    try:
        dataset = db.getDataset(label)
        if dataset is None:
            raise tag_not_found
    except:
        raise tag_not_found
    
    return dataset



def check_for_missing_mandatory_attribute(submission : NewSubmissionModel, attributes : List[AttributeModel]) -> List[AttributeModel]:
    """
    Checks if attributes are present in the submission and takes the 
    dataset attributes as well as the sample attributes into account. 

    Parameters
    ----------
    submission : NewSubmissionModel
        The submission to check for missing attributes
   
    attributes : List[AttributeModel]
        The mandatory attributes.

    Returns 
    -------
        List[AttributeModel]
            The list of attributes that are misssing in the submission. 
            If the list is empty, all attributes were found. 
    """
    datasetAttributeTags = submission.datasetAttributes
    # check dataset attributes first, then sample attributes. 
    attrsNotInDatasetAttributes = [attribute for attribute in attributes if attribute.tag not in datasetAttributeTags]

    # if len(attrsNotInDatasetAttributes) > 0:
    #     #missing mandatory attributes
    #     #they could still be in the sample attributes
    #     sampleAttributesTags = list(submission.samplesAttributes[0].keys()) #extract sample attributes from first item, all samples have the same 
    #     attrNotInSamplteAttr = [attribute for attribute in attrsNotInDatasetAttributes if attribute.tag not in sampleAttributesTags]
    #     return attrNotInSamplteAttr 
    
    return attrsNotInDatasetAttributes

def submission_to_json(submission : NewSubmissionModel, user : UserModel) -> dict:
    """
    Returns a json object and extracts all the data from a new submission. 
    Should exclusively be used when a new submission is created and not to save a json file. 

    Parameters
    ----------
    submission : NewSubmissionModel 
        The submission to create a JSON file from. 
    user : UserModel 
        The user that posted the new submission. 

    Returns
    -------
    dict
        Submission data in a dict format. 
    """

    json = {}
    json["created_on"] = submission.created_on
    #json["created_on_dt"] = datetime.fromtimestamp(submission.created_on).strftime("%m/%d/%Y, %H:%M:%S")
    json["state"] = SubmissionStatesEnums.SUBMITTED
    json["tag"] = submission.tag
    json["title"] = submission.title 
    json["user_tag"] = user.tag
    json["collaborators"] = [user.label for user in submission.collaborators]
    json["n_samples"] = len(submission.sampleNames) 
    json["links"] = [link.model_dump() for link in  submission.links]
    
    ## add metatext 
    json["metatext"] = {}
    for metatext_tag, metatext in submission.metatext.items():
        json["metatext"][metatext_tag] = metatext

    ## add dataset attributes
    json["dataset_attributes"] = {}
    for datasetAttribute in submission.datasetAttributes:
        json["dataset_attributes"][datasetAttribute.tag] = [attr.tag if isinstance(attr,AttributeValueModel) else f"{datasetAttribute.tag}:{attr.key}" for attr in submission.datasetAttributeValues[datasetAttribute.tag]]
    ## add sample names
    json["sample_names"] = submission.sampleNames
    ## add replicate ids 
    json["replicates"] = submission.replicates 
    ## add samples attributes and add the sample name index
    ##genotype samples
    if submission.genotypes is not None:
        samples_genotypes = OrderedDict()
        for n,selected_genotypes in enumerate(submission.genotypes):
            for genotype in selected_genotypes:
                genotype_tag = genotype.tag 
                if genotype_tag not in samples_genotypes:
                    samples_genotypes[genotype_tag] = []
                samples_genotypes[genotype_tag].append(n)
                
        json["samples_genotypes"] = samples_genotypes
    ## sample attributes 
    samplesAttributesJson = {}
    for samplesAttribute in submission.samplesAttributes:
        sampleAttrTag = samplesAttribute.tag
        samplesAttributesJson[sampleAttrTag] = {}
        
    for n,sampleAttributeRow in enumerate(submission.attributeTable):
        #sampleName = submission.sampleNames[n]
        for sampleAttrTag, attributeValues in sampleAttributeRow.items():        
            for attributeValue in attributeValues:
                if isinstance(attributeValue,FeatureModel) and attributeValue.tag is None:
                    #add tag for feature values
                    attributeValuesDict = attributeValue.model_dump(exclude_none=True)
                    attributeValue = FeatureModel(**attributeValuesDict, tag = f"{sampleAttrTag}:{attributeValue.key}")
                
                if attributeValue.tag not in samplesAttributesJson[sampleAttrTag]:
                    #add a list if not yet added, the list is filled with sample indices
                    samplesAttributesJson[sampleAttrTag][attributeValue.tag] = []
                    
                samplesAttributesJson[sampleAttrTag][attributeValue.tag].append(n)
    json["samples_attributes"] = samplesAttributesJson
    ## sample attribute input 
    user_input = {}
    # if submission.samplesAttributesInput is not None:
        
    #     for attribute_tag, sample_attr_input in submission.samplesAttributesInput.items():
    #         if attribute_tag not in samplesAttributesJson: continue
    #         user_input[attribute_tag] = []
    #         for sample_index,i in enumerate(sample_attr_input):
    #             for attribute_value_tag, sample_attr_value_input in i.items():
    #                 #check if the unit matches a given sample attribute, otherwise simply continue and ignore
    #                 if attribute_value_tag not in samplesAttributesJson[attribute_tag] or sample_index not in samplesAttributesJson[attribute_tag][attribute_value_tag]: continue
    #                 props = [{
    #                     "unit_tag" : unit_tag, 
    #                     "value" : input_value_to_standard_unit(value = float(input["value"]), 
    #                                                            prefix = input["prefix"] if "prefix" in input else "NA", 
    #                                                            is_time=unit_tag == "time", 
    #                                                            time_unit = input["time_unit"]),
    #                    } for unit_tag, input in sample_attr_value_input.items()] 
                    
    #                 user_input[attribute_tag].append(
    #                     {
    #                     "attribute_value_tag" : attribute_value_tag,
    #                     "sample_index" : sample_index,
    #                     "input" : props
    #                 })  
    
    # print(submission.samplesAttributesInput)
    # print(user_input)
    # json["samples_attributes_input"] = user_input

    
    
    
    #create timeline
    #overwrite what ever the user cretaed, change? 
    json["timeline"] = TimeLineModel(entries=[TimeLineEntryModel(id=0,comment="Project created", state=SubmissionStatesEnums.SUBMITTED, user_tag=user.tag)])
    return json 



def input_value_to_standard_unit(value, prefix = "NA", is_time : bool = False, time_unit : Literal["s","min","h","d","w","a"] = None):
    ""
    #get the multiplier from Prefix Model 
    
    prefix_multiplier = PrefixEnum[prefix].value
    print(prefix_multiplier)
    if not is_time:
        return value * prefix_multiplier
    else:
        time_unit_multiplier = TimeUnitToSecondsEnum[time_unit].value
        print(time_unit_multiplier)
        return value * prefix_multiplier * time_unit_multiplier