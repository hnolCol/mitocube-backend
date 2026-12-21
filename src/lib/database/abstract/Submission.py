from __future__ import annotations

from abc import abstractmethod, ABC
from collections import OrderedDict
# from datetime import timedelta
from typing import List, Dict, Optional, Tuple, Literal  # , Any
from deprecated import deprecated

import pandas as pd

from config.settings.db import get_db_settings
from config.models.submissions.submissions import DatasetSubmissionModel, AttributeTree
from config.models.submissions.comments import SubmissionCommentModel
from config.models.submissions.quantifications import ProteinGroupQuantificationModel, PrecursorQuantificationModel
from config.models.conditions_applications import ConditionApplicationAttributeModel, ConditionApplicationTreeModel
from config.models.submissions.runs import RunListModel
from config.enums.states import SubmissionStatesEnums
from config.models.calculations.quantile import QuantileModel


class SubmissionSummaryABC(ABC):
    
    @abstractmethod
    def get(self, tag : str) -> List[str]:
        """Creates a summary as a string. 
        This is helpful to extract all required information and 
        put them in an Excel sheet. 

        Parameters
        ----------
        tag : str
            The submission tag

        Returns
        -------
        List[str]
            _Submission summary strings. 
        """

class SubmissionsABC(ABC):
    """Handles Submissions in the backend. 
    Notably, filtering submissions have an extra abstract class (see below)
    
    """
    
    

    @abstractmethod
    def count(self, state : SubmissionStatesEnums = None) -> int:
        """Counts the total number of submissions in the database

        Parameters
        ----------
        state : SubmissionStatesEnums, optional
            Submission state. If provided, the number of submissions in the 
            given state is returned, by default None

        Returns
        -------
        int
            The number of submission. 
        """
        
    
    def contains(self, tag : str) -> bool:
        "Alias for exists()."
        self.exists(tag)
        
   
    @abstractmethod
    def exists(self, tag : str) -> bool:
        """Checks if the given tag is associated with a 
        submission in the database. 

        Parameters
        ----------
        tag : str
            _description_

        Returns
        -------
        bool
            If the submission tag was found. 
        """

    
    @abstractmethod
    def get_research_aim(self, tag: str) -> str:
        "Returns the research aim of the submission by its tag."
    
    @abstractmethod
    def get_title(self, tag : str) -> str:
        "Return the title of a given submission."

    @abstractmethod
    def set_links(self, tag : str, links : List[Dict]) -> bool:
        """Stores the external links of a submission (list of {id, url, comment} dicts)."""

    @abstractmethod
    def get_links(self, tag : str) -> List[Dict]:
        """Returns the external links of a submission (list of {id, url, comment} dicts)."""

    @abstractmethod
    def set_linked_submission(self, tag : str, linked_submission_tag : str, user_tag : str = None) -> bool:
        """Links a submission to another submission (e.g. a repeated experiment)."""

    @abstractmethod
    def get_linked_submission_tag(self, tag : str) -> Optional[str]:
        """Returns the tag of the submission this submission is linked to, or None."""
        
    @abstractmethod
    def set_title(self, tag : str, title : str)-> bool:
        "Sets the title of the submission."
    
    @abstractmethod
    def get_conditions_applications(self, tag : str, attribute_tags : List[str] = None, group_by_attribute : bool = False, group_by_min_state : bool = False) -> List[str]|List[ConditionApplicationAttributeModel]:
        """Returns the condition application tag for the submission by its tag.
        
        Parameters
        ----------
        tag : str
            The submission tag.
        attribute_tag : str, optional
            The attribute tag to filter condition applications, by default None
        group_by_attribute : bool, optional
            If True, the condition applications are grouped by attribute, by default False
        group_by_min_state : bool, optional
            If True, the condition applications are grouped by their minimum state, by default False
        Returns
        -------
        List[str]|List[Dict]
            The condition application tags for the submission.
            If group_by_attribute is True, a list of dictionaries is returned where each dictionary has the following structure:
            ```
            {
                "attribute_tag": str,
                "condition_application_tags": List[str]
            }
            ```
            If group_by_attribute is False, a list of condition application tags (str) is returned.
        """
    @abstractmethod
    def get_defined_attributes(self, tag : str) -> List[str]:
        """Returns a list of all defined attribute tags for a given submission. E.g. all attributes that are defined for a submission, this does not include attributes that are not defined for the submission. This is useful to see which attributes are defined for a submission and which are not."""
         
    @abstractmethod
    def has_genotypes(self, tag : str) -> bool:
        """Checks if the submission has genotypes associated with it."""


    @abstractmethod
    def condition_application_data(self, tag : str) -> List[ConditionApplicationTreeModel]:
        """Gets the condition application data associated with the submission.

        Parameters
        ----------
        tag : str
            The submission tag.

        Returns
        -------
        List[ConditionApplicationTreeModel]
            A list of condition application data associated with the submission.
        """


        
    @abstractmethod
    def get_created_at(self, tag : str) -> float:
        """Returns the created at timestamp of a submission.
        
        Parameters
        ----------
        tag : str
            The submission tag.

        Returns
        -------
        float
            The created at timestamp of the submission.
        """
        
    @abstractmethod
    def get_durations_between_states(state_01 : SubmissionStatesEnums, state_02 : SubmissionStatesEnums, user_tags : List[str] = None, ca_tags : List[str] = None, include_sample_ca : bool = False, genotype_tags : List[str] = None) -> List[Dict]:
        """Returns the duration for each submission between two states. 
        For example, the average duration between SUBMITTED and DONE. 

        Parameters
        ----------
        state_01 : SubmissionStatesEnums
            The first state.
        state_02 : SubmissionStatesEnums
            The second state.

        Returns
        -------
        List[Dict]
            List of dictionaries with the following structure:
            ```
            {
                "submission_tag": str,
                "duration": float # duration in milliseconds
            }
            ```
        """
        pass

    @abstractmethod
    def get_heartbeat(self) -> List[Dict]:
        """Returns for every submission its full state-change history, creation
        timestamp and sample count.

        Returns
        -------
        List[Dict]
            List of dictionaries with the following structure:
            ```
            {
                "submission_tag": str,
                "created_at": float,
                "sample_count": int,
                "history": [
                    {"state_tag": int, "since": float}
                ]
            }
            ```
            The history is ordered ascending by the state-change timestamp, the
            submissions are ordered newest first.
        """
        pass

    @abstractmethod
    def get_current_state_durations(self, states : List[SubmissionStatesEnums] = None) -> List[Dict]:
        """Returns for every submission whose current state is one of the given states
        how long it has been in that state, together with its sample count and creator.

        Parameters
        ----------
        states : List[SubmissionStatesEnums], optional
            The states to include, by default None meaning the open work states
            (SUBMITTED, PROCESSED, MEASURING, ANALYSIS).

        Returns
        -------
        List[Dict]
            List of dictionaries with the following structure:
            ```
            {
                "submission_tag": str,
                "state_tag": int,
                "state_since": float, # timestamp of the state change in milliseconds
                "duration_days": float,
                "sample_count": int,
                "user_tag": str,
                "procedures": List[Dict] # ordered assigned modular procedure  with keys "procedure_tag", "position" and "done"
            }
            ```
        """
        pass

    @abstractmethod
    def get(self, tag : str) -> DatasetSubmissionModel:
        """Returns the submission

        Parameters
        ----------
        tag : str
            The associated tag. 

        Returns
        -------
        DatasetSubmissionModel
            _description_
            
        Exception
        ---------
        ValueError 
            If the tag does not exists 
        """
        
    @abstractmethod
    def get_comments(self, tag : str) -> list:
        "Returns the comments associated with a submission."
        
    @abstractmethod
    def get_samples(self, tag : str, ignore_excluded : bool = False, ignore_lost : bool = False)-> List[str]:
        "Returns the samples of a submission. If ignore_excluded is True, excluded samples are omitted. If ignore_lost is True, lost samples are omitted."
    
    @abstractmethod
    def get_states(self) -> List[int]:
        "Returns the available submission states in the database."

    @abstractmethod
    def get_state_history(self, tag: str) -> List[Dict]:
        """Returns the complete state change history for a submission ordered by timestamp."""
        
    @abstractmethod
    def get_creator(self, tag : str) -> str| None:
        """
        Returns the user tag of the creator of the submission.
        Parameters
        ----------
        tag : str 
            The tag of the submission.  
            
        Returns     
        ------- 
        str   the user tag of the creator of the submission.
        """
    @abstractmethod   
    def get_users(self, tag : str) -> List[str]: 
        """Returns the users that are associated with the submission.
        Parameters 
        ----------
        tag : str
            The tag of the submission.  
        Returns     
        -------     
        List[str]   A list of user tags that are associated with the submission.
        """
    
    
    @abstractmethod
    def get_state(self, tag: str) -> SubmissionStatesEnums:
        """Returns the current state of the submission 
        given by its tag. 

        Parameters
        ----------
        tag : str
            submission tag.  

        Returns
        -------
        SubmissionStatesEnums
            The state of the submission.
        """
        
    @abstractmethod
    def get_views(self, tag : str) -> int:
        "Returns the number of views for a submission."
        
    @abstractmethod
    def get_view_score(self, tag : str) -> float:
        "Returns the view score for a submission. This is used to determine the trending submissions."
    
        
    @abstractmethod
    def get_protein_group_quantification_count(self, user_tags : List[str] = None, ca_tags : List[str] = None, include_sample_ca : bool = False, genotype_tags : List[str] = None) -> pd.DataFrame:
        """Returns the number of protein group quantifications for each submission. 

        Returns
        -------
        pd.DataFrame
             A data frame with the following columns:
            ```
                - 'submission_tag' (str) : The submission tag
                - 'protein_group_quantification_count' (int) : The number of protein group quantifications for the submission
                - 'user_tag' (str) : The user tag of the creator of the submission
                - 'created_at' (float) : The created at timestamp of the submission
            ```
            A dictionary with submission tags as keys and the number of protein group quantifications as values.
        """
    
    
    @abstractmethod
    def get_quantification_distribution(self, submission_tag : str, quantification_type : Literal["proteins","protein_groups","precursors"], annotation_tag : str = None) -> QuantileModel:
        """Returns the distribution of quantification values for a given submission and quantification type. The distribution is represented as a QuantileModel instance."""
    
    @abstractmethod
    def insert(self, tag : str, title : str, user_tag : str, collaborators : List[str] = None) -> bool:
        """Adds a new submission to the database. 

        Parameters
        ----------
        tag : str
            The tag of the submission.
        title : str
            The title of the submission.
        user_tag : str
            The user tag of the creator of the submission.
        collaborators : List[str], optional
            A list of collaborators for the submission, by default None

        Returns
        -------
        bool
            _description_
            
            
        Exception
        ---------
        ProteomeNotFoundError 
            If the proteome is not yet in the database. 
        
        """
    @abstractmethod
    def is_quantified(self, tag : str, quant_tags : List[str], quantification_type : Literal["protein_groups","precursors", "proteins"],  ) -> pd.Series:
        "Batch check if a feature is quantified in a submission. Returns a pandas series with the feature tag as index and a boolean as value." 
    @abstractmethod
    def insert_protein_quantifications(self, tag : str, quantifications : List[ProteinGroupQuantificationModel]) -> int:   
        """
        Inserts protein quantifications for a given submission.

        Parameters
        ----------
        tag : str
            The tag of the submission.
        quantifications : List[Dict]
            List of protein quantifications to insert.

        Returns
        -------
        int
            Number of inserted protein quantifications.
        """
    @abstractmethod
    def insert_precursor_quantifications(self, tag : str, quantifications : List[PrecursorQuantificationModel], batch_size : int = 600, transaction_batch_size : int = 400, delete_if_exists : bool = False) -> int:   
        """
        Inserts precursor quantifications for a given submission.

        Parameters
        ----------
        tag : str
            The tag of the submission.
        quantifications : List[PrecursorQuantificationModel]
            List of precursor quantifications to insert.
        batch_size : int, optional
            The number of quantifications sent to the database per query, by default 600
        transaction_batch_size : int, optional
            The number of rows per internal transaction (IN TRANSACTIONS OF ... ROWS), by default 400
        delete_if_exists : bool, optional
            Whether to delete existing precursor quantifications of the submission before inserting, by default False

        Returns
        -------
        int
            Number of inserted precursor quantifications.
        """
        
        
    @abstractmethod
    def remove_multiple_comparison_metrices(self, tag : str) -> bool:
        """Removes the multiple comparison statistics for a given submission tag. This can be used to remove the statistics before recalculating them. Neo4J implementation. 

        Parameters
        ----------
        tag : str
            The submission tag.

        Returns
        -------
        bool
            True if the statistics were removed successfully, False otherwise.
        """
    
    @abstractmethod
    def transform_quantification_to_zscore_along_samples(self,tag : str) -> bool:
        """
        Transforms the quantification values for a given sample in a submission to z-scores.
        """
        

    @abstractmethod
    def transform_quantification_to_zscore_along_protein_groups(self,tag : str) -> bool:
        """
        Transforms the quantification values for a given submission to z-scores.
        """
        
    @abstractmethod
    def transform_quantification_to_log2(self, tag : str) -> bool:
        "" 
        
    @abstractmethod  
    def insert_research_aim(self, tag : str, research_aim : str, user_tag : str) -> bool:
        """Inserts a research aim for a given submission.

        Parameters
        ----------
        tag : str
            The submission tag
        research_aim : str
            The research aim to insert
        user_tag : str
            The user tag of the user inserting the research aim

        Returns
        -------
        bool
            True if the research aim was inserted successfully, False otherwise
        """        

    @abstractmethod
    def insert_view(self, tag : str, user_tag : str) -> bool:
        "Inserts a view for a submission."

    @abstractmethod
    def insert_comment(self, tag : str, comment : SubmissionCommentModel):
        "Inserts a comment for a submission." 
        
        
    @abstractmethod
    def insert_attributes(self, tag : str, traits : List[AttributeTree]) -> bool:
        """Inserts the dataset attributes for a submission. 
        The dataset attributes are the traits that are associated with the submission.
        """
        
    
    @abstractmethod
    def delete(self, tag : str) -> bool:
        """_summary_

        Parameters
        ----------
        tag : str
            _description_

        Returns
        -------
        bool
            _description_
        """


    @abstractmethod
    def update_state(self, tag : str, new_state : SubmissionStatesEnums, user_tag : str) -> bool: #model for meta data.
        """Updates the state of a submission.

        Parameters
        ----------
        tag : str
            The submission tag 
        new_state : SubmissionStatesEnums
            The new state the submission is in.
        user_tag : str 
            The user that changed the state. 
        Returns
        -------
        bool
            _description_
        """
    @abstractmethod
    def quantification_exists(self, tag : str, type : Literal["proteins","precursors","any"]) -> bool:
        """Checks if samples have quantification data for a given submission."""
        pass

    @abstractmethod
    def get_protein_group_counts_by_year(self, years : List[int] = None, states : List[str] = None, user_tags : List[str] = None, ca_tags : List[str] = None, include_sample_ca : bool = False, genotype_tags : List[str] = None) -> pd.DataFrame:
        """Returns per-year protein group statistics: the sum of quantified protein groups of all
        submissions created in that year and the number of those submissions. Only submissions
        that have protein group quantifications are included, so protein_groups / submissions
        is the average number of quantified protein groups per quantified submission.
        All filters are optional; None or empty lists mean no filtering.

        Returns
        -------
        pd.DataFrame
            One row per year with the columns 'year', 'protein_groups' and 'submissions'.
        """
        pass
 

    @abstractmethod
    def get_proteins_in_submission(self, tag: str) -> List[str]:
        """
        Returns all protein tags that are quantified in a submission.
        
        Parameters
        ----------
        tag : str
            The submission tag
            
        Returns
        -------
        List[str]
            List of protein tags
        """
    @abstractmethod
    def get_proteomes(self, tag: str) -> List[str]:
        """Returns the proteome tags that are associated with a submission. This can be used to filter the proteomes that are shown for a submission. Neo4J implementation.

        Parameters
        ----------
        tag : str
            The submission tag.

        Returns
        -------
        List[str]
            The proteome tags that are associated with the submission.
        """

    @abstractmethod
    def get_tags_by_proteome(self, proteome_tag: str) -> List[str]:
        """Returns the tags of all submissions that are associated with the given proteome
        via a condition application of the attribute 'att_proteome'.

        Parameters
        ----------
        proteome_tag : str
            The proteome tag (trait tag of the att_proteome condition applications).

        Returns
        -------
        List[str]
            The submission tags associated with the proteome.
        """

    @abstractmethod
    def get_zscore_matrix(self, tag: str) -> pd.DataFrame:
        """Returns the quantification matrix of a submission as a DataFrame with protein (group)
        tags as index and sample tags as columns. Uses the per-sample z-score
        (q.z_score_sample) where available and falls back to the raw value (q.value).
        Excluded and lost samples are not included. Quantifications on both Protein and
        ProteinGroup nodes are included.

        Parameters
        ----------
        tag : str
            The submission tag.

        Returns
        -------
        pd.DataFrame
            Protein group tags x sample tags matrix of quantification values.
        """

    @abstractmethod
    def edit_condition_applications(self, tag: str, attribute_trees: List[AttributeTree]) -> bool:

        """Edits a condition application that is connected to the submission.
        Replaces the existing CA relationship with a new one, without deleting the CA node itself.
        """
    @abstractmethod
    def insert_state_history(self,tag : str, state_history : List[Dict]):
        """Inserts the state history for a submission. This is used to keep track of the state changes of a submission. This can be used for auditing purposes. This should be called when a state change occurs. The state history is a list of dictionaries with the following keys:
        - state: the state of the submission
        - created_at: the timestamp of the state change
        - user_tag: the user tag of the user who made the state change

        Parameters
        ----------
        tag : str
            The submission tag.
        state_history : List[Dict]
            The state history to insert.
        """
        
    @abstractmethod
    def set_state(self, tag: str, state: SubmissionStatesEnums, user_tag : str) -> bool:
        """Sets the state of a submission. If the state already exists, it is updated. 
        If the state does not exist, it is skipped and nothing happens.    """
    
    
    @abstractmethod
    def insert_runlist(self, submission_tag: str, runlist: RunListModel, user_tag: str) -> bool:
        """Inserts a runlist for a given submission. If a runlist already exists for the submission, it is replaced with the new one.

        Parameters
        ----------
        submission_tag : str
            The submission tag.
        runlist : RunListModel
            The runlist to insert.
        user_tag : str
            The user tag of the user inserting the runlist.

        Returns
        -------
        bool
            True if the runlist was inserted successfully, False otherwise.
        """
    @abstractmethod
    def get_runlist(self, submission_tag: str, rl_tag: str) -> Optional[RunListModel]: 
        "Returns the runlist for a given submission tag. If no runlist is found, None is returned."

    @abstractmethod
    def list_runlists(self, submission_tag: str) -> List[RunListModel]: 
        "Returns a list of all runlists for a given submission tag. If no runlists are found, an empty list is returned."

    @abstractmethod
    def delete_runlist(self, submission_tag: str, rl_tag: str) -> bool:  
        "Deletes the runlist for a given submission tag. Returns True if the runlist was deleted successfully, False otherwise."

    @abstractmethod
    def get_stats_outdated(self, tag: str) -> bool:
        "Checks if the cached statistics for this submission are outdated (e.g. due to sample exclusion changes)."
       
    @abstractmethod
    def clear_stats_outdated(self, tag: str) -> bool:
        "Clears the stats-outdated flag for a submission after recalculation."
       

    @abstractmethod
    def update_owner(self, tag: str, user_tag: str, add_prev_user_to_collaborators: bool = False) -> bool:
        "Replaces the creator of a submission with a different user."


    @abstractmethod
    def set_collaborators(self, tag: str, collaborator_tags: List[str], replace: bool = True) -> bool:
        "Sets or extends the collaborators of a submission."
        

    @abstractmethod
    def get_collaborator_tags(self, tag: str) -> List[str]:
        "Returns the user tags of the collaborators of the submission."

    @abstractmethod
    def remove_collaborator(self, tag: str, user_tag: str) -> bool:
        "Removes the collaboration access (COLLABORATES) of the given user for the submission. Returns False when the user was not a collaborator."

    @abstractmethod
    def get_tags_since(self, since : float = None) -> List[Dict]:
        """Returns the tags and created_at timestamps of all submissions that
        were created at or after the given timestamp.

        Parameters
        ----------
        since : float, optional
            Epoch milliseconds. Submissions created at or after this timestamp
            are returned. If None, all submissions are returned, by default None

        Returns
        -------
        List[Dict]
            List of dicts with keys 'tag' and 'created_at' ordered by creation
            time ascending.
        """

class SubmissionFilterABC(ABC):
    
    
    
    @abstractmethod
    def get_all_tags(self, limit : int = None) -> List[str]:
        """Returns all submission tags in the database. 
        A submission that has data is also called a 'dataset' but every 
        'dataset' is a submission. 

        Parameters
        ----------
        limit : int, optional
            The maximum number of submissions that are returned. If None, all tags are returned, by default None

        Returns
        -------
        List[str]
            The submission tags in the database. 

        Raises
        ------
        Exception
            _description_
        """
        
    @abstractmethod
    def get_counts(self, tags : List[str] = None, by : Literal["user","state","attribute","attribute_value","research_group"] = "state") -> pd.DataFrame:
        """Returns the number of submissions/dataset associated with a certain param tag. A common
        use case would be to ask the question how many and which dataset/submission tags are associated with 
        a certain user or state or attribute_value (for example: Hypoxia, LC-Instrument)

        Parameters
        ----------
        tags : List[str]
            List of tags to consider, if None all submission are considered, by default None
        by : Literal[&quot;user&quot;,&quot;state&quot;,&quot;attribute&quot;,&quot;attribute_value&quot;], optional
            group counts by specific param. For example, setting by = "user" will list all submissions by 
            all users, by default "state"

        Returns
        -------
        pd.DataFrame
            The submission counts as a data frame, contains the following columns:
            ```
                - 'tag' (str) : The associated tag (user.tag, state.tag, attribute.tag or attribute_value.tag)
                - 'count' (int) : The count of submissions associated with the tag. 
                - 'tags' (List[str]) : The list of submission tags associated with the given tag.
            ```
        Raises
        ------
        Exception
            If the database query throws an exception. 
        """
        
    @abstractmethod
    def get_counts_by_year(self, by : Literal["research_group","user","trait"] = "research_group", entity : Literal["submission","sample"] = "submission", years : List[int] = None, states : List[SubmissionStatesEnums] = None, research_group_tags : List[str] = None, attribute_tag : str = None, group_entity : Literal["trait","condition_application"] = "trait", user_tags : List[str] = None, ca_tags : List[str] = None, include_sample_ca : bool = False, genotype_tags : List[str] = None) -> pd.DataFrame:
        """Returns the number of submissions or samples grouped by research group, user or trait and the calendar year derived from the submission's created_at.

        Submissions are attributed to their creator only, hence for by = "research_group" each submission is counted exactly once for the creator's research group.
        For by = "trait" submissions are grouped either by the tag of the traits of their condition applications ((Submission)-[:HAS_APPLICATION]->(ConditionApplication)-[:INSTANCE_OF]->(Trait), group_entity = "trait") or by the condition application tags (group_entity = "condition_application"), optionally restricted to condition applications of the given attribute tag.

Each submission is counted at most once per group and year, even if it has several condition applications matching the same trait. A submission with multiple distinct traits therefore contributes one count to each of its traits — the value is the number of submissions having the trait, not the number of trait occurrences.

        Parameters
        ----------
        by : Literal["research_group","user","trait"], optional
            The property to group by, by default "research_group"
        entity : Literal["submission","sample"], optional
            The entity to count, by default "submission"
        years : List[int], optional
            Restrict to these calendar years, if None all years are considered, by default None
        states : List[SubmissionStatesEnums], optional
            Restrict to submissions in one of these states, if None all submissions are considered, by default None
        research_group_tags : List[str], optional
            Restrict to submissions created by members of these research groups, if None all research groups are considered, by default None
        attribute_tag : str, optional
            Only for by = "trait": restrict the counted condition applications to this attribute tag, if None all attributes are considered, by default None
        group_entity : Literal["trait","condition_application"], optional
            Only for by = "trait": group by the trait tags ("trait") or by the condition application tags ("condition_application"), by default "trait"

        Returns
        -------
        pd.DataFrame
            The counts as a data frame with the columns 'group', 'year' and 'value'.

        Raises
        ------
        Exception
            If the database query throws an exception.
        """
        pass

    @abstractmethod
    def get_counts_by_state(self, user_tags : List[str] = None, ca_tags : List[str] = None, include_sample_ca : bool = False, genotype_tags : List[str] = None) -> pd.DataFrame:
        """Counts the submissions grouped by their current (latest) state.
        All filters are optional; None or empty lists mean no filtering.

        Returns
        -------
        pd.DataFrame
            One row per state with the columns 'state_tag' and 'value'.
        """
        pass

    @abstractmethod
    def get_quantiles_by_year(self, metric : Literal["duration", "samples_per_submission"] = "duration", state_01 : SubmissionStatesEnums = SubmissionStatesEnums.SUBMITTED, state_02 : SubmissionStatesEnums = SubmissionStatesEnums.DONE, years : List[int] = None, states : List[SubmissionStatesEnums] = None, user_tags : List[str] = None, ca_tags : List[str] = None, include_sample_ca : bool = False, genotype_tags : List[str] = None) -> pd.DataFrame:
        """
        Returns per-year quantile summaries of a submission metric, bucketed by the calendar year
        derived from the submission's created_at.

        For metric = "duration" the value is the duration in milliseconds between the two given
        states (same computation as get_durations_between_states), for
        metric = "samples_per_submission" it is the number of samples belonging to the submission.

        Parameters
        ----------
        metric : Literal["duration", "samples_per_submission"], optional
            The metric to summarize, by default "duration"
        state_01 : SubmissionStatesEnums, optional
            Only for metric = "duration": the first state, by default SUBMITTED
        state_02 : SubmissionStatesEnums, optional
            Only for metric = "duration": the second state, by default DONE
        years : List[int], optional
            Restrict to these calendar years, if None all years are considered, by default None
        states : List[SubmissionStatesEnums], optional
            Restrict to submissions in one of these states, if None all submissions are considered, by default None

        Returns
        -------
        pd.DataFrame
            One row per year with the columns 'year', 'min', 'q25', 'median', 'q75', 'max' and 'N'.
        """
        pass

    def get_trending(self, tags : List[str] = None, limit : int = 10) -> List[str]:
        """Returns the trending submissions based on the view score.

        Parameters
        ----------
        limit : int, optional
            The maximum number of trending submissions to return, by default 10

        Returns
        -------
        List[str]
            A list of submission tags ordered by their view score in descending order.
        """
        
    @abstractmethod
    def group_by_state(self, tags : List[str] = None) -> Dict[str, List[str]]:
        """Groups the submission tags by state. 
        Parameters
        ----------
        tags : List[str], optional
            The submission tags to consider, if None all submission are considered, by default None

        Returns
        -------
        Dict[str, List[str]]
            A dictionary where the keys are the state tags and the values are the submission tags associated with the state. 
        """
    def group_by_research_group(self, tags = None) -> Dict[str, List[str]]:
        """Groups the submissions by the research group of their creator and returns the tags of each group.

        Parameters
        ----------
        tags : List[str]
            The submission tags to use. If None, all tags in the database are used.

        Returns
        -------
        Dict[str, List[str]]
            A dictionary with the research group tag as key and a list of submission tags as value.
        """
    @abstractmethod
    def group_by_date(self, tags = None) -> Dict[str, List[str]]:
        """Groups the submissions by their creation date and returns the counts of each date.

        Parameters
        ----------
        tags : List[str]
            The submission tags to use. If None, all tags in the database are used.
            If tags is an empty list, an empty dictionary is returned.

        Returns
        -------
        Dict[str, List[str]]
            A dictionary with the creation date as key and a list of submission tags as value.
            The keys are the creation dates and the values are lists of submission tags.
            If no submissions are found, an empty dictionary is returned.
            
        Raises
        ------
        TypeError
            If the tags parameter is not a list of strings or None.
        """
    @abstractmethod
    def get_user_submission_scope_tags(self, user_tag : str) -> List[str]:
        """Get the submission scope for a given user (e.g. where the user has access to)."""
    
    @abstractmethod
    def get_published_submission_tags(self) -> List[str]:
        """Returns the tags of all submissions whose latest state is PUBLISHED.
        Published submissions are visible to every user."""
    
    
    @abstractmethod
    def find_v2(self,
            current_user_tag : str,
            search_string : str = None,
            state : List[int] = None,
            min_state : int = None,
            trait_tags : List[str] = None,
            attribute_tag : List[str]= None,
            ca_tags: List[str] = None,
            protein_tags: List[str] = None,
            ca_search_string : str = None,
            user_tags : List[str] = None,
            genotype_tag : List[str] = None,
            consortium_tags : List[str] = None,
            research_group_tags : List[str] = None,
            include_sample_ca : bool = False,
            ordered : bool = True,
            sort_order : Literal["asc", "desc"] = "desc",
            ca_match_all : bool = True,
            sample_state : int = None,
            limit : int = 10) -> List[str]:
        """Single-query variant of find(). Returns the submission tags that match
        all given filters. Intended as the replacement for find() once the results
        are confirmed to be identical."""

    @abstractmethod
    def count_v2(self,
            current_user_tag : str,
            search_string : str = None,
            state : List[int] = None,
            min_state : int = None,
            trait_tags : List[str] = None,
            attribute_tag : List[str]= None,
            ca_tags: List[str] = None,
            protein_tags: List[str] = None,
            ca_search_string : str = None,
            user_tags : List[str] = None,
            user_role : Literal["creator", "collaborator", "any"] = "any",
            genotype_tag : List[str] = None,
            consortium_tags : List[str] = None,
            research_group_tags : List[str] = None,
            include_sample_ca : bool = False,
            sample_state : int = None,
            ca_match_all : bool = True) -> int:
        """Single-query count variant of the find_v2 filtering. Counts the matching
        submissions without materializing the tags."""

    @abstractmethod
    def filter_by_consortium(self, consortium_tags : List[str], submission_tags : List[str] = None, limit : int = None, ordered : bool = True) -> List[str]:
        """Returns the submission tags that are shared (approved) with the given consortiums.

        Parameters
        ----------
        consortium_tags : List[str]
            The tags of the consortiums. A submission is returned if it is shared with any of them.
        submission_tags : List[str], optional
            If given, the filter is applied only to these submission tags, by default None
        limit : int, optional
            The maximum number of tags to return, by default None
        ordered : bool, optional
            If True, the tags are ordered by creation date, by default True

        Returns
        -------
        List[str]
            The submission tags shared with the consortium.
        """

    @abstractmethod
    def has_user_access(self, user_tag : str, submission_tag : str) -> bool:
        """Checks if a user has access to a submission. 
        This is useful to check if a user can access a submission before returning the submission data. 

        Parameters
        ----------
        user_tag : str
            The tag of the user.
        submission_tag : str
            The tag of the submission.

        Returns
        -------
        bool
            True if the user has access to the submission, False otherwise.
        """
    
    @abstractmethod
    def sort_by_state_duration(self, tags : List[str], limit : int = None) -> List[str]:
        """Sorts the submission tags by how long they have been in their current state,
        longest duration first. The sorting is performed on the given list of submission tags.

        Parameters
        ----------
        tags : List[str]
            The list of submission tags to sort.
        limit : int, optional
            The maximum number of submission tags to return, by default None

        Returns
        -------
        List[str]
            The sorted list of submission tags by current-state duration in descending order.
        """

    @abstractmethod
    def sort_by_views(self, tags : List[str], limit : int = 10) -> List[str]:
        """Sorts the submission tags by the number of views in descending order. 
        The sorting is performed on the given list of submission tags. 
        If the limit is provided, only the top N submission tags are returned. 

        Parameters
        ----------
        tags : List[str]
            The list of submission tags to sort.
        limit : int, optional
            The maximum number of submission tags to return, by default 10

        Returns
        -------
        List[str]
            The sorted list of submission tags by views in descending order.
        """

    @abstractmethod
    def sort_by_samples(self, tags : List[str], limit : int = None) -> List[str]:
        """Sorts the submission tags by their number of samples in descending order.
        The sorting is performed on the given list of submission tags.

        Parameters
        ----------
        tags : List[str]
            The list of submission tags to sort.
        limit : int, optional
            The maximum number of submission tags to return, by default None

        Returns
        -------
        List[str]
            The sorted list of submission tags by sample count in descending order.
        """

    @abstractmethod
    def filter_by_condition_applications(
        self,
        attribute_tag: List[str] = None,
        trait_tags: List[str] = None,
        ca_tags: List[str] = None,
        ca_search_string: str = None,
        submission_tags: List[str] = None,
        include_sample_ca: bool = False,
        match_all: bool = True,
        limit: int = None,
        ordered: bool = True,
    ) -> List[str]:
        """Filters the submission tags by the condition applications. 
        The filtering is performed on the given list of submission tags. 
        If the limit is provided, only the top N submission tags are returned. 

        Parameters
        ----------
        attribute_tag : List[str], optional
            The list of attribute tags to filter by, by default None
        trait_tags : List[str], optional
            The list of trait tags to filter by, by default None
        ca_tags : List[str], optional
            The list of condition application tags to filter by, by default None
        ca_search_string : str, optional
            A string to search for in the condition application tags, by default None
        submission_tags : List[str], optional
            The list of submission tags to filter, if None all submission are considered, by default None
        include_sample_ca : bool, optional
            If True, the filtering is performed on the sample condition applications as well, by default False
        match_all : bool, optional
            If True, all condition applications must match, if False any condition application can match, by default True
        limit : int, optional
            The maximum number of submission tags to return, by default None
        ordered : bool, optional
            If True, the results are ordered by the submission creation date in descending order, by default True

        Returns
        -------
        List[str]
            The filtered list of submission tags.
        """

        
    @abstractmethod
    def find_similar(self, tag : str, current_user_tag : str = None, limit : int = 5, include_sample_ca : bool = False, classify_access : bool = False) -> List[Dict]:
        """Finds the submissions that are most similar to the given submission.

        Similarity is based on the overlap of the genotypes of the submissions'
        samples and of their condition applications. The score is the Jaccard
        index of the union of both sets. The shared genotypes, condition
        applications and traits are returned alongside the score so it is
        transparent what actually matched.

        Parameters
        ----------
        tag : str
            The tag of the submission to find similar submissions for.
        current_user_tag : str, optional
            The tag of the requesting user. If provided, candidates are
            restricted to the submissions the user has access to, unless
            classify_access is True, by default None
        classify_access : bool, optional
            If True (together with current_user_tag), the scope filter is
            dropped and every candidate is classified by the requesting
            user's relation to it ('own_group', 'scope' or 'no_access')
            instead, by default False
        limit : int, optional
            The maximum number of similar submissions to return, by default 5
        include_sample_ca : bool, optional
            If True, condition applications that are connected to samples of a
            submission are considered in addition to the ones connected to the
            submission itself, by default False

        Returns
        -------
        List[Dict]
            A list of dicts with keys 'submission_tag', 'score', 'genotypes',
            'condition_applications' and 'traits', ordered by descending
            score. If classify_access is True and current_user_tag is
            provided, each dict also has an 'access' key.
        """

    @abstractmethod
    def filter_by_user(self, user_tags : List[str], submission_tags : List[str] = None, role : Literal["creator", "collaborator", "any"] = "any", limit : int = None, ordered : bool = True) -> List[str]:
        """Filters the submission tags by the user tags. 
        The filtering is performed on the given list of submission tags. 
        If the limit is provided, only the top N submission tags are returned. 

        Parameters
        ----------
        user_tags : List[str]
            The list of user tags to filter by.
        submission_tags : List[str], optional
            The list of submission tags to filter, if None all submission are considered, by default None
        role : Literal["creator", "collaborator", "any"], optional
            The role of the user in the submission, by default "any"
        limit : int, optional
            The maximum number of submission tags to return, by default None
        ordered : bool, optional
            If True, the results are ordered by the submission creation date in descending order, by default True

        Returns
        -------
        List[str]
            The filtered list of submission tags.
        """