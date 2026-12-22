from __future__ import annotations
import pandas as pd
from abc import abstractmethod, ABC
from typing import List, Dict, Optional, Tuple, Literal  # , Any
from config.enums.states import SubmissionStatesEnums
from config.models.attributes import AttributeModel, AttributeUnitResponseModel, AttributeValueModel, AttributeValuesBySubmissionModel, AttributeTreeNode, AttributeTraitResponseModel, InsertTraitModel, UpdateTraitModel
from config.models.feature import FeatureNeoModel 

class AttributesABC(ABC):
    """Attributes are used in the app to 
    ensure a controlled vocabulary for sample
    submission and meta data collection.
    
    Attributes can handle multiple inputs by users:
    
    a ) Attributes can have specific attributes values that
    are defined for a specific attributes.
    For example, the attribute att_compound (Chemical Compounds)
    has the values: dmso (DMSO), cccp (CCCP). 
    
    b ) features (proteins) might be used as input values 
    for attributes. (has_feature_value = True). This attribute
    can then exclusively be defined by a feature. 
    
    
    Several attributes have the option to be define by numeric input. 
    For example, a drug treatment might be defined by 
    1) concentration 
    2) time of treatment 
    
    See also
    --------
    
    - AttributeModel and AttributeValueModel
    
    """
    
    @abstractmethod
    def allow_input(self, tag : str) -> bool:
        """Returns if an attribute allows input values. 
        If True, the attribute can be defined by a user input. 
        If False, the attribute can only be defined by a specific
        attribute value or feature. 
        
        Parameters
        ----------
        tag : str
            The attribute tag. 

        Returns
        -------
        bool
            If the attribute allows user input. 
        """
    
    @abstractmethod
    def count(self) -> int:
        """The number of attributes

        Returns
        -------
        int
            The number of attributes in the
            database.
        """

    @abstractmethod
    def delete(self, tag : str) -> bool:
        """Deletes an attribute and its attribute values by its attribute tag. 
        If an attribute is deleted, all associated values should also be deleted. 
        
        Please note that deleting attributes might lead to submissions that are not
        defined anymore. Assume a sample is described by an attribute and it is deleted. 
        
        Hence, this function should not be used regularly.

        Parameters
        ----------
        tag : str
            The attribute or attribute_value tag. 

        Returns
        -------
        bool
            If the deletion was executed successfully 
        """
    
        
    @abstractmethod 
    def exists(self, tag : str = None, trait : str = None) -> bool:
        """Checks if an attribute or attribute value exists by its tag. 

        Parameters
        ----------
        tag : str, default None
            The attribute tag.
        value : str, default None
            The attribute value tag. 
        Returns
        -------
        bool
            _description_
            
        Raises
        ------
        ValueError if tag and value are both None 
        """
           
    
    
    @abstractmethod
    def get(self, 
            tags : List[str] = None,
            attribute_groups : str|List[Literal['dataset', 'filter', 'genotype', 'mandatory', 'qc', 'sample', 'user']] = None,
            attribute_group_operator : Literal["any", "all"] = "any",
            min_state : SubmissionStatesEnums = None, 
            limit : int = None,
            group_by : Literal["attribute_group","min_state"] = None) -> List[str]|Dict[str, List[str]]:
        
        """Returns attributes by their tags. If the tag is not in the 
        database it is simply ignored. 

        Parameters
        ----------
        tags : List[str], optional
            The attribute tags, by default None (all attributes returned)
        attribute_group : Literal['dataset', 'filter', 'genotype', 'mandatory', 'qc', 'sample', 'user'] 
            Attribute group. If given, only attributes of the specified group is returned.
        attribute_group_operator : Literal['any', 'all'], optional
            How multiple attribute groups are combined: 'any' (default) matches attributes of at least
            one of the groups, 'all' matches only attributes that are part of every given group.
        Returns
        -------
        List[str]
            The list of attributes associated with the provided tags. Please note
            that if the tag is not found, the attribute is simply ignored.
            If tags is None, all attributes are returned. 

        Raises
        ------
        Exception
            _description_
        """
    @abstractmethod
    def get_abbr(self, tag : str) -> Optional[str]:
        """Returns the abbreviation of an attribute by its tag.

        Parameters
        ----------
        tag : str
            The attribute tag.

        Returns
        -------
        Optional[str]
            The abbreviation of the attribute, or None if not found.
        """
        
    @abstractmethod
    def get_attribute_group_tags(self, limit : int = None) -> List[str]:
        """Returns the attribute group tags present in the database."""
        
    @abstractmethod
    def get_attribute_hierarchy(self, tags : List[str], submission_tag : str) -> List[AttributeTreeNode]:
        """Returns the hierarchy of the attributes, that 
        match the given tags. 

        Parameters
        ----------
        tags : List[str]
            The attribute tags to get the hierarchy for. 
            
        Returns
        --------
        List[AttributeTreeNode]
            The hierarchy as given such as a list of keys
                - tag 
                - IS_PARENT_OF 
            
            
        """
        

    @abstractmethod
    def get_groups(self, tag : str) -> List[str]:
        "Returns the attribute's group tags."
        
    @abstractmethod
    def get_values_by_submission_tag(self, submission_tag : str, tags : List[str] = None) -> List[AttributeValueModel]:
        ""
        
        
    # @abstractmethod
    # def get_attributes_and_values_for_submission(self, submission_tag : str) -> AttributeResponseModel:
    #     """Returns the attribute/value properties and values that are associated with a 
    #     submission tag. This includes dataset as well as sample attributes. The attributes should be sorted by
    #     the attribute priority and the min_state properties.

    #     Parameters
    #     ----------
    #     submission_tag : str
    #         The submission tag

    #     Returns
    #     -------
    #     Dict[]
    #         _description_
    #     """
        
    @abstractmethod    
    def get_attributes_by_search_string(self, 
                                                   search_string : str, 
                                                   min_state : SubmissionStatesEnums = SubmissionStatesEnums.SUBMITTED, 
                                                   limit : int = None,
                                                   param_name : Literal["allow_for_dataset",
                                                                        "mandatory_for_submission",
                                                                        "allow_as_filter",
                                                                        "allow_for_genotype",
                                                                        "allow_for_measurement",
                                                                        "allow_for_qc",
                                                                        "mandatory_for_active"] = None) -> List[Tuple[AttributeModel,List[AttributeValueModel]]]:
        ""
    
    @abstractmethod    
    def find_attributes_and_traits(self, 
                                                   search_string : str = None, 
                                                   min_state : SubmissionStatesEnums = SubmissionStatesEnums.SUBMITTED, 
                                                   limit : int = None,
                                                   attribute_tags : List[str] = None,
                                                   attribute_groups : Literal['dataset', 'filter', 'genotype', 'mandatory', 'qc', 'sample', 'user'] = None,
                                                   include_parent_paths : bool = False
                                                    ) -> List[AttributeTraitResponseModel]:
        """Finds attributes and attribute values by a search string the minimal required 
        state as well as a boolean param can be set. 
        TODO: Rename to find? 

        Parameters
        ----------
        search_string : str
            The search string to find an attribute. 
        min_state : SubmissionStatesEnums, optional
            The minimal state of a submission/dataset that is required. Certain attribute can only be 
            selected if the submission is in specific state. For example, you can only set the 
            mass spectrometer if the samples are being measured, by default SubmissionStatesEnums.SUBMITTED
        limit : int, optional
            The maximum of attributes to return

        Returns
        -------
        List[Tuple[AttributeModel,List[AttributeValueModel]]]
            If an attribute value matches the search string, the attribute must always be returned. 
        """

    
    
    @abstractmethod
    def get_parent_chains(self, tags : List[str]) -> Dict[str, List[str]]:
        """Returns the ordered ancestor chain (root first) for each attribute tag.
        Only attributes with a single unambiguous ancestor chain receive a
        non-empty result.

        Parameters
        ----------
        tags : List[str]
            The attribute tags for which the ancestor chains should be returned.

        Returns
        -------
        Dict[str, List[str]]
            Maps each attribute tag to its ordered ancestor chain (root first).
        """



    
    
    @abstractmethod
    def get_attribute_values_by_dataset_tags(self, 
                                             dataset_tags : List[str], 
                                             attribute_tags : list[str] = None, 
                                             attribute_value_tags : List[str] = None) -> List[AttributeValuesBySubmissionModel]:
        """Finds all the attribute values that are assigned to a dataset and returns the number of dataset
        that match each attribute value. This is a convenient function to get the datasets tags that have 
        an attribute value and how many are used, as used in a filtering approach. 

        Parameters
        ----------
        dataset_tags : List[str]
            The list of dataset tags to consider. 
        attribute_tags : list[str], optional
            Subset of attribute tags to consider, if None all the attribute available are considered, by default None
        attribute_value_tags : List[str], optional
            Subset of attribute value tags, by default None

        Returns
        -------
        List[AttributeValuesBySubmissionModel]
            The result of the query given by a list of AttributeValuesBySubmissionModel with the following 
            properties:
                - attribute_value (AttributeValueModel|FeatureNeoModel) : The attribute Value
                - tags (List[str]) : List of dataset tags that have the attribute value
                - counts (int) : The number of datasets tags, equals len(tags)
        """
    @abstractmethod
    def get_min_state(self, tag : str) -> SubmissionStatesEnums:
        """Returns the minimum state for the given attribute tag."""
    
    @abstractmethod
    def get_priority(self, tag : str) -> int:
        """Returns the priority of the attribute with the given tag."""
        
    @abstractmethod
    def get_mandatory_attributes(self, state : SubmissionStatesEnums = None)->List[AttributeModel]:
        """Mandatory attributes that are required to fill in
        at the submission state. 

        Parameters
        ----------
        state 
            Return mandatory attributes for the given state only. 


        Returns
        -------
        List[AttributeModel]
            The required attributes for a submission.

        Raises
        ------
        Exception
            If the database query returns an error. 
        """
        
    @abstractmethod
    def get_attributes_for_user(self) -> List[AttributeModel]:
        "Returns the attributes that can be used for the user."
        
    @abstractmethod
    def find_attribute(self, search_string : str, 
                       attribute_group : Literal['dataset', 'filter', 'genotype', 'mandatory', 'qc', 'sample', 'user'] = None, 
                       min_state : SubmissionStatesEnums = None,
                       limit : int = 20,
                       group_by : Literal["attribute_group"] = None) -> List[str]|Dict[str, List[str]]:
        "Finds attribute tags"
    
    @abstractmethod
    def find_trait(self, search_string : str, attribute_tag : str = None, limit : int = None) -> List[str]:
        """Finds a trait tag by a search string. The search space might be limited by defining an attribute_tag (e.g. 
        only traits of the attribute can be found.)

        Parameters
        ----------
        search_string : str
            The search string matching th tag or the description. 
        attribute_tag : str, optional
            _description_, by default None
        limit : int, optional
            _description_, by default None

        Returns
        -------
        List[str]
            Matching traits tags. 
        """
         
         
        
    @abstractmethod
    def get_children(self, tag : str) -> List[str]:
        "Returns a list of children attribute tags. If no children define, an empty list is returned."
        
    @abstractmethod
    def get_parents(self, tag : str) -> List[str]:
        "Returns the parent attribute tag. If no parent defined, an empty list is returned."
        
    @abstractmethod
    def get_required_trait_owner_tags(self, required_trait_tags : List[str]) -> Dict[str, List[str]]:
        """Maps each given trait tag to the attribute tags that have this trait (HAS_TRAIT).
        Traits without any owning attribute map to an empty list."""
        
    @abstractmethod
    def validate_required_traits_for_parents(self, parents : List[str], required_trait_tags : List[str]) -> List[str]:
        """Returns the required trait tags that are not a trait of any of the given parent
        attributes or of any of their ancestors. A required trait of an attribute must belong
        to one of its parents or to an attribute further up the hierarchy."""
    
    @abstractmethod
    def get_ancestors(self, tag : str) -> List[str]:
        """Returns all ancestor attribute tags of an attribute, closest parent first. If the
        attribute has no parents, an empty list is returned."""
        
    @abstractmethod
    def get_required_trait_owner_map(self, tag : str) -> Dict[str, List[str]]:
        """Maps each required trait tag of the attribute to the attribute tags that own the
        trait, resolved via the HAS_TRAIT relationship from the unique trait tag."""
        
    @abstractmethod
    def get_trait_tags(self, tag : str = None, limit : int = None) ->  List[AttributeValueModel]:
        "Return the trait_tags for a given attribute_tag"
        
    @abstractmethod
    def get_trait_text(self, tag : str) -> str:
        "Returns the text associated with a trait tag. If not found, an empty string is returned."
        
    @abstractmethod
    def count_traits(self, tag : str) -> int:
        """Returns the number of traits for a single attribute tag"""
        
    @abstractmethod
    def insert(self, tag : str, text : str, priority : int = 500, abbreviation : str = None, min_state : SubmissionStatesEnums =  SubmissionStatesEnums.SUBMITTED, allow_input : bool = False, group_tags : List[str] = [], children : List[str] = [], required_trait_tags : List[str] = [], placeholder : str = None) -> bool:
        """Inserts an attribute and corresponding attribute_values to the database. 
        

        Parameters
        ----------
        tag : str
            The attribute tag.
        text : str
            The attribute text.
        priority : int, optional
            The attribute priority, by default 500
        group_tags : List[str], optional
            The attribute group tags, by default []
        children : List[str], optional
            The children attribute tags, by default []
        required_trait_tags : List[str], optional
            The required trait tags, by default []

        Returns
        -------
        bool
            If the insertion was successful. 
            
        Exception
        ---------
        ValueError
            If the attribute exists already in the database.
        ValueError
            If the attribute_tag is already in the database. 
        """
        
    
        
    @abstractmethod
    def update(self, tag : str,  attribute : AttributeModel, attribute_values : List[AttributeValueModel] = None) -> bool:
        """Updates an attribute and its values. 

        Parameters
        ----------
        attribute : AttributeModel
            _description_
        attribute_values : List[AttributeValueModel], optional
            _description_, by default None

        Returns
        -------
        bool
            _description_
        """
    
    
    @abstractmethod
    def unit(self, tag : str) -> List[AttributeUnitResponseModel]:
        """_summary_

        Parameters
        ----------
        tag : str
            _description_

        Returns
        -------
        List[AttributeUnitResponseModel]
            _description_

        Raises
        ------
        Exception
            _description_
        """
        
        
    @abstractmethod
    def values(self, tags : List[str]) -> List[AttributeValueModel| FeatureNeoModel]:
        """Returns the attribute values given by their tags.
        If a tag is not present in the database, it is simply ignored. 

        Parameters
        ----------
        tags : List[str]
            The list of attribute values

        Returns
        -------
        [AttributeValueModel|FeatureNeoModel]
            The list of attribute values / features. 
        """


    @abstractmethod
    def insert_trait(self, trait: InsertTraitModel) -> bool:
        """Inserts a trait for an attribute. Refuses to insert a trait whose tag is already
        taken by a dual-label node (e.g. :Modification:Trait); such nodes must be managed
        through their dedicated endpoints. Raises ValueError in that case."""

    @abstractmethod
    def update_trait(self, trait_tag: str, trait: UpdateTraitModel) -> bool:
        """Updates a trait's properties (text, description, priority). """
    

    @abstractmethod
    def delete_trait(self, trait_tag: str) -> bool:
        """Deletes a trait if it's not connected to any condition appplication by the relationship [:INSTANCE_OF].
           Raises ValueError if the trait is still in use."""
        
    @abstractmethod
    def export_attributes_and_traits(self) -> dict:
        """Exports all attributes and traits in the seed-file JSON format used by _utils_insert_from_file,
        so it can be fed into a new MitoCube instance."""

    @abstractmethod
    def export_traits_by_attribute_tag(self, tag: str) -> List[dict]:
        """Exports all traits (full properties) for a single attribute."""