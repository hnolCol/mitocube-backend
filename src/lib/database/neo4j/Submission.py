import json
import math
import re
from typing import Literal, List , Dict, Optional
from neo4j import Driver, Result 
import pandas as pd 
import datetime

from config.models.searches import FulltextSearchResult
from config.models.submissions.comments import SubmissionCommentModel
from config.models.submissions.runs import RunListModel, AnalyticRunModel
from lib.database.abstract.Submission import SubmissionFilterABC, SubmissionsABC, SubmissionSummaryABC
from lib.database.abstract.Meta import MetaABC
from lib.database.abstract.Attributes import AttributesABC
from lib.database.abstract.Proteomes import ProteomesABC
from lib.database.abstract.ConditionApplications import ConditionApplicationABC
from lib.database.abstract.Users import UserABC 
from lib.database.abstract.ResearchGroup import ResearchGroupABC
from lib.database.abstract.Consortium import ConsortiumABC
from lib.database.Neo4JDatabase import Neo4JFactory
from config.enums.users.roles import UserRolesEnum
from config.enums.states import SubmissionStatesEnums
from config.models.submissions.submissions import AttributeTree
from config.models.submissions.quantifications import ProteinGroupQuantificationModel, PrecursorQuantificationModel
from config.models.conditions_applications import ConditionApplicationAttributeModel, ConditionApplicationStateAttributeModel, ConditionApplicationStateModel, ConditionApplicationTreeModel
from services.random_generators import get_random_string
from services.encryption import create_hierarchical_hash
from lib.data.ranking.FeatureRanking import FeatureRanking
import numpy as np
from itertools import combinations, islice


from config.models.calculations.quantile import QuantileModel
from lib.cache.scope_cache import invalidate_cached_scope, invalidate_all_cached_scopes, get_cached_scope, cache_scope


def build_combined_attribute_rows(df : pd.DataFrame) -> pd.DataFrame:
    """Builds synthetic dual-attribute rows for the multiple comparison metrics. For every pair of attributes
    a sample carries, the condition application tags of both attributes are combined into a single group key so
    that exclusivity can be resolved at the level of attribute combinations (e.g. genotype x treatment).

    Parameters
    ----------
    df : pd.DataFrame
        DataFrame with the columns protein_group_tag, value, attribute_tag, ca_tags, sample_tag. The ca_tags
        column holds a comma separated string of condition application tags for one attribute of one sample.

    Returns
    -------
    pd.DataFrame
        DataFrame with the same columns, where attribute_tag is the synthetic combined attribute tag
        ('<attribute_tag_a>__<attribute_tag_b>') and ca_tags is the union of both attributes' tags.
    """
    attribute_tags = sorted(df["attribute_tag"].dropna().unique())
    if len(attribute_tags) < 2:
        return pd.DataFrame(columns=["protein_group_tag", "value", "attribute_tag", "ca_tags", "sample_tag"])

    pivot = df.pivot(index=["protein_group_tag", "sample_tag"], columns="attribute_tag", values="ca_tags")
    values = df.groupby(["protein_group_tag", "sample_tag"])["value"].first().reindex(pivot.index)

    frames = []
    for attribute_tag_a, attribute_tag_b in combinations(attribute_tags, 2):
        if attribute_tag_a not in pivot.columns or attribute_tag_b not in pivot.columns:
            continue
        pair = pivot[[attribute_tag_a, attribute_tag_b]].dropna()
        if pair.empty:
            continue
        ca_tags = [
            ",".join(sorted(set(str(ca_a).split(",")) | set(str(ca_b).split(","))))
            for ca_a, ca_b in zip(pair[attribute_tag_a].to_numpy(), pair[attribute_tag_b].to_numpy())
        ]
        frames.append(pd.DataFrame({
            "protein_group_tag" : pair.index.get_level_values("protein_group_tag"),
            "value" : values.loc[pair.index].to_numpy(),
            "attribute_tag" : f"{attribute_tag_a}__{attribute_tag_b}",
            "ca_tags" : ca_tags,
            "sample_tag" : pair.index.get_level_values("sample_tag")
        }))
    if len(frames) == 0:
        return pd.DataFrame(columns=["protein_group_tag", "value", "attribute_tag", "ca_tags", "sample_tag"])
    return pd.concat(frames, ignore_index=True)


def chunk_dict(d, size):
    it = iter(d.items())
    while True:
        chunk = dict(islice(it, size))
        if not chunk:
            break
        yield chunk
def _build_stats_filter(submission_var : str, user_tags : List[str] = None, ca_tags : List[str] = None, include_sample_ca : bool = False, genotype_tags : List[str] = None):
    """Builds WHERE conditions and parameters for the user/condition-application/genotype filters of the statistics endpoints.
    All filters are optional; None or empty lists mean no filtering. The user filter matches creators and collaborators
    (same semantics as the submission query endpoints), the condition-application filter matches submission-level
    condition applications and, with include_sample_ca = True, sample-level ones as well. The ca_tags filter matches
    submissions containing any of the given condition applications. The genotype filter requires all given genotypes
    to be present in the submission's samples."""
    where = []
    params = {}
    if user_tags is not None and len(user_tags) > 0:
        where.append(f"EXISTS {{ MATCH (u:User)-[:CREATED|COLLABORATES|VIEWER]->({submission_var}) WHERE u.tag IN $user_tags }}")
        params["user_tags"] = user_tags
    if ca_tags is not None and len(ca_tags) > 0:
        ca_match = [f"EXISTS {{ MATCH ({submission_var})-[:HAS_APPLICATION]->(ca:ConditionApplication) WHERE ca.tag IN $ca_tags }}"]
        if include_sample_ca:
            ca_match.append(f"EXISTS {{ MATCH ({submission_var})-[:HAS_SAMPLE]->(:Sample)-[:HAS_APPLICATION]->(ca:ConditionApplication) WHERE ca.tag IN $ca_tags }}")
        where.append("(" + " OR ".join(ca_match) + ")")
        params["ca_tags"] = ca_tags
    if genotype_tags is not None and len(genotype_tags) > 0:
        where.append(f"ALL(g IN $genotype_tags WHERE EXISTS {{ MATCH ({submission_var})-[:HAS_SAMPLE]->(:Sample)-[:HAS_GENOTYPE]->(gen:Genotype {{tag : g}}) }})")
        params["genotype_tags"] = genotype_tags
    return where, params


class Neo4JSubmissions(SubmissionsABC):

    def __init__(self, driver : Driver, meta : MetaABC, proteomes : ProteomesABC, condition_applications : ConditionApplicationABC) -> None:
        self._meta = meta
        self._driver = driver
        self._proteomes = proteomes
        self._condition_applications = condition_applications

    

    def _m_insert_timeline(self, tag :str, timeline : List[Dict]):
        """_summary_

        Parameters
        ----------
        tag : str
            _description_
        timeline : List[Dict]
            {
                "state" : state_tag,
                "timestamp" : timestamp,
                'user_tag' : user_tag
            }
        """
        if self.exists(tag) is False:
            raise ValueError("Submission with this tag does not exist. Please create the submission first.")



    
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
        query = (
            "MATCH (submission:Submission) "
        )
        
        if state is not None:
            query += " WHERE EXISTS {(submission)-[:IN_STATE]->(state:State {tag : $state})} "
        
        query += "RETURN count(submission)"
         
        r = self._driver.execute_query(query,routing_="r",result_transformer_=Result.value, state = state)
        
        if isinstance(r,list) and len(r) > 0:
            return r[0]
        return 0

    
    def delete(self, tag: str) -> bool:
        return super().delete(tag)
    
    def exists(self, tag: str) -> bool:
        "Checks if the submission exists."
        query = (
            "WITH EXISTS {(submission:Submission {tag : $tag})} as submission_exists "
            "RETURN submission_exists "
        )    
        r = self._driver.execute_query(query, tag = tag, result_transformer_=Result.value)
        return r[0]
    
    
    def get_samples(self, tag : str, ignore_excluded : bool = False, ignore_lost : bool = False) -> List[str]:
        "" 
        query = (
            "MATCH (submission:Submission)-[:HAS_SAMPLE]->(sample:Sample) "
            "WHERE submission.tag = $tag ")
        if ignore_excluded:
            query += "AND coalesce(sample.excluded, false) = false "
        if ignore_lost:
            query += "AND coalesce(sample.lost, false) = false "
            
        query +="RETURN sample.tag ORDER BY sample.sample_index"
        
        r = self._driver.execute_query(query,routing_="r",result_transformer_=Result.value, tag=tag)
        return r
    
    def get_states(self) -> List[int]:
        "Returns the available submission states in the database." #this should be moved to SubmissionStateDB class 
        
        query = (
            "MATCH (state:State) "
            "RETURN state.tag "
        )
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value)
        return r 
    
    
    def get_research_aim(self, tag: str) -> str:
        """
        This function is designed to retrieve the research aim based on a specified tag.
        
        :param tag: A tag is a keyword or label that helps categorize or identify a specific topic or
        area of interest. In the context of your function `get_research_aim`, the tag parameter likely
        refers to a specific tag or keyword related to a research aim or objective. This parameter is
        used to retrieve the
        :type tag: str
        """
        "Returns the research aim of the submission."
        query = (
            "MATCH (submission:Submission {tag : $tag})-[:HAS_AIM]->(aim:ResearchAim) "
            "RETURN aim.text "
        )
        r =  self._driver.execute_query(query, routing_="r", tag = tag, result_transformer_=Result.value)
        return r[0] if len(r) > 0 else None

    def set_links(self, tag : str, links : List[Dict]) -> bool:
        """Stores the external links of a submission as a JSON string property on the Submission node."""
        query = (
            "MATCH (submission:Submission {tag : $tag}) "
            "SET submission.links = $links_json "
            "RETURN submission.tag AS tag "
        )
        r = self._driver.execute_query(query, routing_="w", tag = tag, links_json = json.dumps(links), result_transformer_=Result.value)
        return len(r) > 0

    def get_links(self, tag : str) -> List[Dict]:
        """Returns the external links of a submission (list of {id, url, comment} dicts)."""
        query = (
            "MATCH (submission:Submission {tag : $tag}) "
            "RETURN submission.links AS links "
        )
        r = self._driver.execute_query(query, routing_="r", tag = tag, result_transformer_=Result.value)
        if len(r) == 0 or r[0] is None:
            return []
        return json.loads(r[0])

    def set_linked_submission(self, tag : str, linked_submission_tag : str, user_tag : str = None) -> bool:
        """Links a submission to another submission (e.g. a repeated experiment) via a LINKED_TO
        relationship and a linked_submission_tag property on the Submission node."""
        query = (
            "MATCH (submission:Submission {tag : $tag}), (linked:Submission {tag : $linked_submission_tag}) "
            "MERGE (submission)-[r:LINKED_TO]->(linked) "
            "SET submission.linked_submission_tag = $linked_submission_tag, r.created_at = coalesce(r.created_at, timestamp()) "
            "RETURN submission.tag AS tag "
        )
        r = self._driver.execute_query(query, routing_="w", tag = tag, linked_submission_tag = linked_submission_tag, result_transformer_=Result.value)
        return len(r) > 0

    def get_linked_submission_tag(self, tag : str) -> Optional[str]:
        """Returns the tag of the submission this submission is linked to, or None."""
        query = (
            "MATCH (submission:Submission {tag : $tag}) "
            "RETURN submission.linked_submission_tag AS linked "
        )
        r = self._driver.execute_query(query, routing_="r", tag = tag, result_transformer_=Result.value)
        return r[0] if len(r) > 0 else None

    def get_state(self, tag: str) -> SubmissionStatesEnums:
        "This returns the current state of the submission. To see all states of the submission use history"
        
        query = (
            "MATCH (submission:Submission)-[r:IN_STATE]->(s:State) "
            "WHERE submission.tag = $tag "
            "RETURN s.tag ORDER BY r.created_at DESC LIMIT 1 "
        )
        
        r = self._driver.execute_query(query, routing_="r", tag = tag, result_transformer_=Result.value)
        if len(r) == 0: raise ValueError("No state found or submission does not exist.")
        return r[0]

    def get_state_history(self, tag: str) -> List[Dict]:
        """Returns the complete state change history for a submission ordered by timestamp.
        
        Parameters
        ----------
        tag : str
            The submission tag
            
        Returns
        -------
        List[Dict]
            List of state changes with keys:
            - state_tag: the state tag
            - state_name: the state name  
            - created_at: timestamp of the state change
            - user_firstname: first name of user who made the change
            - user_lastname: last name of user who made the change
        """
        query = (
            "MATCH (submission:Submission {tag: $tag})-[r:IN_STATE]->(state:State) "
            "WHERE r.created_at IS NOT NULL "
            "OPTIONAL MATCH (u:User {tag: r.user_tag}) "
            "RETURN state.tag AS state_tag, state.s AS state_name, "
            "r.created_at AS created_at, "
            "u.firstname AS user_firstname, u.lastname AS user_lastname "
            "ORDER BY r.created_at ASC"
        )
        r = self._driver.execute_query(query, routing_="r", tag=tag, result_transformer_=Result.data)
        return r
    
    def get_title(self, tag : str) -> str:
        ""
        query = (
            "MATCH (submission:Submission {tag : $tag}) "
            "RETURN submission.title "
        )
        
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value, tag = tag)
        if len(r) == 0: raise ValueError("No submission found for this tag or no title given..")
        return r[0]
    
    def set_title(self, tag : str, title : str)-> bool:
        "Sets the title of the submission."
    
        query = ("MATCH (submission:Submission {tag : $tag}) "
                 "SET submission.title = $title, submission.updated_at = timestamp() "
                 "RETURN true")
        r = self._driver.execute_query(query, routing_="w", result_transformer_=Result.value, tag = tag, title = title)
        return r[0] if len(r) > 0 else False


    def get_created_at(self, tag : str ) -> float:
        query = (
            "MATCH (submission:Submission {tag : $tag}) "
            "RETURN submission.created_at "
        )
        
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value, tag = tag)
        if len(r) == 0: raise ValueError("No submission found for this tag or no created_at given..")
        return r[0]
    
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
        
        query = "MATCH (submission:Submission {tag : $tag})-[:CREATED]-(user:User) RETURN user.tag" 
        
        r = self._driver.execute_query(query, routing_="r", tag = tag, result_transformer_=Result.value)
        return r[0] if len(r) > 0 else None


    def get_conditions_applications(self, tag : str, attribute_tags : List[str] = None, group_by_attribute : bool = False, group_by_min_state : bool = False) -> List[str]|List[ConditionApplicationAttributeModel]|List[ConditionApplicationStateModel]|List[ConditionApplicationStateAttributeModel]: #TODO: make Dict a pydanitc model
        """Returns the condition application tag for the submission by its tag. """

        query =  "MATCH (submission:Submission {tag : $tag})-[:HAS_APPLICATION]->(condition:ConditionApplication) " 
        if attribute_tags and len(attribute_tags) > 0:
            query += "WHERE EXISTS {(condition)-[:OF_ATTRIBUTE]->(aa:Attribute) WHERE aa.tag IN $attribute_tags} "
        if group_by_min_state and group_by_attribute:
            query += ("MATCH (condition)-[:OF_ATTRIBUTE]->(a:Attribute)-[:REQUIRES_STATE]->(state:State) "
                      "WITH a, state, collect(condition.tag) AS condition_tags "
                      "ORDER BY a.priority DESC "
                      "WITH state, collect({attribute_tag : a.tag, condition_application_tags : condition_tags}) AS attribute_conditions "
                      "RETURN state.tag, attribute_conditions ")
        elif group_by_attribute:
            query += "MATCH (condition)-[:OF_ATTRIBUTE]->(a:Attribute) RETURN a.tag, collect(condition.tag) "
        elif group_by_min_state:
            query += ("MATCH (condition)-[:OF_ATTRIBUTE]->(a:Attribute)-[:REQUIRES_STATE]->(state:State) ORDER BY a.priority DESC "
                      "RETURN state.tag, collect(condition.tag) ")
        else:
            query += "RETURN collect(condition.tag) "
            
        r = self._driver.execute_query(query, routing_="r", tag = tag, attribute_tags = attribute_tags, result_transformer_=Result.values if group_by_attribute or group_by_min_state else Result.value)
        if group_by_attribute and group_by_min_state:
            return [ConditionApplicationStateAttributeModel(state_tag = ri[0], attribute_conditions = [ConditionApplicationAttributeModel(attribute_tag = ac["attribute_tag"], condition_application_tags = ac["condition_application_tags"]) for ac in ri[1]]) for ri in r]
        if group_by_attribute:
            return [ConditionApplicationAttributeModel(attribute_tag = ri[0], condition_application_tags = ri[1]) for ri in r]
        if group_by_min_state:
            return [ConditionApplicationStateModel(state_tag = ri[0], condition_application_tags = ri[1]) for ri in r]
        return r[0] if len(r) > 0 else []


    def get_defined_attributes(self, tag : str) -> List[str]:
        """Returns a list of all defined attribute tags for a given submission. E.g. all attributes that are defined for a submission, this does not include attributes that are not defined for the submission. This is useful to see which attributes are defined for a submission and which are not."""
         
        query = (
            "MATCH (submission:Submission {tag : $tag})-[:HAS_APPLICATION]->(condition:ConditionApplication)-[:OF_ATTRIBUTE]->(attribute:Attribute) "
            "OPTIONAL MATCH (condition)-[:HAS_VALUE*0..]->(cv:ConditionValue)-[:OF_ATTRIBUTE]->(a:Attribute) "
            "RETURN attribute.tag, collect(a.tag) "
        )
        r = self._driver.execute_query(query, routing_="r", tag = tag, result_transformer_=Result.data)
        flat_attributes = set()
        for ri in r:
            flat_attributes.add(ri["attribute.tag"])
            for at in ri["collect(a.tag)"]:
                flat_attributes.add(at)
        return list(flat_attributes)
        
        

    def has_quantification_distribution(self, qd_tag : str) -> bool:
        """Checks if a quantification distribution exists for a given submission and quantification type."""
        query = (
            "MATCH (qd:QuantificationDistribution {tag : $qd_tag}) "
            "RETURN count(qd) > 0 "
        )
        r = self._driver.execute_query(query, routing_="r", qd_tag = qd_tag, result_transformer_=Result.value)
        return r[0] if len(r) > 0 else False

    def get_quantification_distribution(self, submission_tag : str, quantification_type : Literal["protein_groups","precursors"], annotation_tag : str = None, remove_outlier : bool = True) -> QuantileModel:
        """Returns the distribution of quantification values for a given submission and quantification type. The distribution is represented as a QuantileModel instance."""
        qd_tag = create_hierarchical_hash(data = {"submission_tag" : submission_tag, "quantification_type" : quantification_type, "annotation_tag" : annotation_tag, "remove_outlier" : remove_outlier})
        dataset_distribution_exists = self.has_quantification_distribution(qd_tag=qd_tag)
        if dataset_distribution_exists:
            
            query = (
                "MATCH (qd:QuantificationDistribution {tag : $qd_tag}) "
                "RETURN qd.min AS min, qd.q25 AS q25, qd.m AS m, qd.q75 AS q75, qd.max AS max, qd.N AS N "
            )
            r = self._driver.execute_query(query, routing_="r", qd_tag = qd_tag, result_transformer_=Result.data)
            if len(r) > 0:
                return QuantileModel(tag=submission_tag, min=r[0]["min"], q25=r[0]["q25"], m=r[0]["m"], q75=r[0]["q75"], max=r[0]["max"], N=r[0]["N"])
            
        query = "MATCH (submission:Submission {tag : $submission_tag})-[:HAS_SAMPLE]->(sample:Sample) WHERE coalesce(sample.excluded, false) = false AND coalesce(sample.lost, false) = false "

        if quantification_type == "protein_groups":
            query += "MATCH (sample)-[q:QUANTIFIED]->(pg:ProteinGroup) "
            if annotation_tag is not None:
                query += "WHERE EXISTS {(pg)-[:HAS_PROTEINS]->(p:Protein)<-[:ANNOTATES]-(a:Annotation {tag : $annotation_tag})} "
        elif quantification_type == "precursors":
            query += "MATCH (sample)-[q:QUANTIFIED]->(pr:Precursor) "
        else:
            raise ValueError("Invalid quantification type. Must be one of 'protein_groups' or 'precursors'.")
        query += "RETURN q.value AS value "
        
        r = self._driver.execute_query(query, routing_="r", submission_tag=submission_tag, quantification_type=quantification_type, annotation_tag=annotation_tag, result_transformer_=Result.value)
        
        if len(r) == 0: raise ValueError("No quantifications found for this submission and quantification type.")
        
        qm = QuantileModel(tag = submission_tag, min = np.min(r), q25 = np.percentile(r, 25), m = np.median(r), q75 = np.percentile(r, 75), max = np.max(r), N = len(r))
        
        self.insert_quantification_distribution(submission_tag=submission_tag, qd_tag=qd_tag, quantification_type=quantification_type, distribution=qm, annotation_tag=annotation_tag, remove_outlier=remove_outlier)
        
        return qm 


    def insert_quantification_distribution(self, submission_tag : str, qd_tag : str, quantification_type : Literal["protein_groups","precursors"], distribution : QuantileModel, annotation_tag : str = None, remove_outlier : bool = True) -> bool:
        """Inserts the quantification distribution for a given submission and quantification type. This can be used to store pre-calculated distributions for faster retrieval."""
        
        
        query = (
            "MATCH (submission:Submission {tag : $submission_tag}) "
            "MERGE (qd:QuantificationDistribution {tag : $qd_tag}) "
            "SET qd.submission_tag = $submission_tag, qd.quantification_type = $quantification_type, qd.annotation_tag = $annotation_tag, qd.created_at = timestamp(), qd.min = $min, qd.q25 = $q25, qd.m = $m, qd.q75 = $q75, qd.max = $max, qd.N = $N, qd.outlier_removed = $remove_outlier "
            "RETURN true "
        )
        r = self._driver.execute_query(query, routing_="w", 
                                       submission_tag=submission_tag, 
                                       qd_tag=qd_tag, quantification_type=quantification_type,
                                       min=distribution.min, q25=distribution.q25, m=distribution.m, 
                                       q75=distribution.q75, max=distribution.max, N=distribution.N, 
                                       result_transformer_=Result.value, annotation_tag=annotation_tag, outlier_removed=remove_outlier)
        return r[0] if len(r) > 0 else False


    def is_quantified(self, tag : str, quant_tags : List[str], quantification_type : Literal["protein_groups","precursors", "proteins"],  ) -> pd.Series:
        
        if quantification_type == "protein_groups":
            query = (
                "UNWIND $quant_tags AS tag "
                "WITH tag, EXISTS { "
                "    MATCH (submission:Submission {tag : $tag})-[:HAS_SAMPLE]->(sample:Sample)-[q:QUANTIFIED]->(pg:ProteinGroup {tag : tag}) "
                "  } as quantified "
                "RETURN tag, quantified "
            )
            
        elif quantification_type == "precursors":
            query = (
                "UNWIND $quant_tags AS tag "
                "WITH tag, EXISTS { "
                "    MATCH (submission:Submission {tag : $tag})-[:HAS_SAMPLE]->(sample:Sample)-[q:QUANTIFIED]->(pr:Precursor {tag : tag}) "
                "} as quantified "
                "RETURN tag, quantified "
            )
        elif quantification_type == "proteins":
            query = (
                "UNWIND $quant_tags AS tag "
                "WITH tag, EXISTS {"
                "    MATCH (:Submission {tag: $tag})-[:HAS_SAMPLE]->(:Sample)-[:QUANTIFIED]->(:ProteinGroup)-[:HAS_PROTEINS]->(p:Protein {tag: tag})"
                "} AS quantified "
                "RETURN tag, quantified"
            )
        
        df = self._driver.execute_query(query, routing_="r", tag = tag, quant_tags = quant_tags, result_transformer_=Result.to_df)
        
        return pd.Series(index=df["tag"].values, data=df["quantified"].values)

    def condition_application_data(self, tag : str) -> List[ConditionApplicationTreeModel]:
        """Gets the condition application data associated with the genotype.

        Parameters
        ----------
        tag : str
            The submission tag.

        Returns
        -------
        List[ConditionApplicationTreeModel]
            A list of condition application tree models associated with the submission.
        """

        query = (
            "MATCH (s:Submission)-[:HAS_APPLICATION]->(ca:ConditionApplication) "
            "WHERE s.tag = $tag "
            "RETURN ca"
        )

        ca_tags = self._driver.execute_query(query, tag=tag, routing_="r", result_transformer_=Result.value)
        return [self._condition_applications.get_tree(tag=ca_tag) for ca_tag in ca_tags]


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
        
        query = (
                "MATCH (submission:Submission {tag : $tag})<-[:COLLABORATES|CREATED]-(user:User) "
                "RETURN collect(DISTINCT user.tag) "
        )
        r = self._driver.execute_query(query, routing_="r", tag = tag, result_transformer_=Result.value) 
        return r[0] if len(r) > 0 else []
    
    def get_unique_tag(self) -> str:
        """Generates a unique tag for a submission.""" 
        tag = get_random_string(N=10)
        while self.exists(tag):
            tag = get_random_string(N=10)
        return tag


    def get_durations_between_states(self, state_01 : SubmissionStatesEnums, state_02 : SubmissionStatesEnums, user_tags : List[str] = None, ca_tags : List[str] = None, include_sample_ca : bool = False, genotype_tags : List[str] = None) -> List[Dict]:
        """Returns the duration between states for all submissions that have been in both states."""
        filter_conditions, filter_params = _build_stats_filter("submission", user_tags, ca_tags, include_sample_ca, genotype_tags)
        where_clause = ""
        if len(filter_conditions) > 0:
            where_clause = "WHERE " + " AND ".join(filter_conditions) + " "
        query = (
            "MATCH (s2:State {tag : $state_02})<-[r2:IN_STATE]-(submission:Submission)-[r1:IN_STATE]->(s1:State {tag : $state_01}) "
            + where_clause +
            "WITH submission, (r2.created_at - r1.created_at) AS duration, r2, r1 "
            "ORDER BY submission.tag, duration DESC "
            "WITH submission, collect(duration) AS durations "
            "RETURN {submission_tag: submission.tag, duration: durations[0]} "
        )
        r = self._driver.execute_query(query, routing_="r", state_01 = state_01, state_02 = state_02, result_transformer_=Result.value, **filter_params)
        return r

    def get_current_state_durations(self, states : List[SubmissionStatesEnums] = None) -> List[Dict]:
        """Returns for every submission whose current state is one of the given states
        how long it has been in that state (longest first), together with its sample count and creator."""
        if states is None or len(states) == 0:
            states = [SubmissionStatesEnums.SUBMITTED, SubmissionStatesEnums.PROCESSED, SubmissionStatesEnums.MEASURING, SubmissionStatesEnums.ANALYSIS]
        state_tags = [int(state) for state in states]
        query = (
            "MATCH (submission:Submission)-[r:IN_STATE]->(state:State) "
            "WHERE r.created_at IS NOT NULL "
            "WITH submission, state, r ORDER BY r.created_at DESC "
            "WITH submission, collect({state_tag: state.tag, state_since: r.created_at}) AS rels "
            "WITH submission, rels, head(rels) AS current "
            "WHERE current.state_tag IN $state_tags "
            "OPTIONAL MATCH (user:User)-[:CREATED]->(submission) "
            "OPTIONAL MATCH (submission)-[:HAS_SAMPLE]->(sample:Sample) "
            "WHERE coalesce(sample.excluded, false) = false AND coalesce(sample.lost, false) = false "
            "WITH submission, current, rels, user, count(DISTINCT sample) AS sample_count "
            "OPTIONAL MATCH (submission)-[pr:IN_PROCEDURE]->(procedure:ModularProcedure) "
            "WITH submission, current, rels, user, sample_count, "
            "collect({procedure_tag: procedure.tag, position: pr.position, done: pr.done}) AS procedure_links "
            "RETURN {submission_tag: submission.tag, state_tag: current.state_tag, state_since: current.state_since, "
            "duration_days: (timestamp() - current.state_since) / 86400000.0, sample_count: sample_count, user_tag: user.tag, "
            "procedures: [p IN procedure_links WHERE p.procedure_tag IS NOT NULL], "
            "history: reverse([rel IN rels | {state_tag: rel.state_tag, state_since: rel.state_since}])} "
            "ORDER BY current.state_since ASC "
        )
        r = self._driver.execute_query(query, routing_="r", state_tags = state_tags, result_transformer_=Result.value)
        return r

    def get_heartbeat(self) -> List[Dict]:
        """Returns for every submission its full state-change history (state tag and
        timestamp of the change), together with its creation timestamp and its sample count.
        The history is ordered ascending by the state-change timestamp, the submissions
        are ordered descending by creation timestamp (newest first)."""
        query = (
            "MATCH (submission:Submission) "
            "OPTIONAL MATCH (submission)-[r:IN_STATE]->(state:State) "
            "WHERE r.created_at IS NOT NULL "
            "WITH submission, [rel IN collect({state_tag: state.tag, since: r.created_at}) "
            "WHERE rel.state_tag IS NOT NULL] AS history "
            "OPTIONAL MATCH (creator:User)-[:CREATED]->(submission) "
            "OPTIONAL MATCH (submission)-[:HAS_SAMPLE]->(sample:Sample) "
            "WHERE coalesce(sample.excluded, false) = false AND coalesce(sample.lost, false) = false "
            "WITH submission, history, creator, count(DISTINCT sample) AS sample_count "
            "ORDER BY submission.created_at DESC, submission.tag ASC "
            "RETURN {submission_tag: submission.tag, created_at: submission.created_at, "
            "user_tag: creator.tag, sample_count: sample_count, history: history} AS heartbeat "
        )
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value)
        for entry in r:
            entry["history"] = sorted(entry["history"], key=lambda rel: rel["since"])
        return r

    def has_genotypes(self, tag : str) -> bool:
        """Checks if the submission has genotypes associated with it."""
        query = (
            "WITH EXISTS {(sub:Submission {tag : $tag})-[:HAS_SAMPLE]->(s:Sample)-[:HAS_GENOTYPE]->(g:Genotype)} as genotype_exists "
            "RETURN genotype_exists "
        )
        r = self._driver.execute_query(query, tag = tag, result_transformer_=Result.value)
        return r[0]


    def insert(self, tag : str, title : str, user_tag : str, collaborators : List[str] = None, created_at : float = None) -> bool:
        ""
        if self.exists(tag):
            raise ValueError("Submission with this tag already exists. Use the update function to update the submission.")
        query = (
            "MERGE (submission:Submission {tag : $tag}) "
            "SET submission.title = $title, submission.created_at = coalesce($created_at, timestamp()), submission.user_tag = $user_tag "
            "WITH submission "
            "MATCH (u:User {tag : $user_tag}) "
            "MERGE (u)-[:CREATED]->(submission) "
            "WITH submission "
            "UNWIND $collaborators as collaborator_tag "
            "MATCH (c:User {tag : collaborator_tag}) "
            "MERGE (submission)<-[collaboration:COLLABORATES]-(c) "
            "ON CREATE SET collaboration.created_at = timestamp() "
        )
        
        self._driver.execute_query(query, routing_="w", tag = tag, title = title, user_tag = user_tag, collaborators = collaborators, created_at = created_at)
        invalidate_cached_scope(user_tag)
        for collaborator_tag in (collaborators or []):
            invalidate_cached_scope(collaborator_tag)
        return True

    def insert_view(self, tag : str, user_tag : str, decay_rate : float = math.log(2)/(5 * 24)) -> bool:
        """Inserts a view for a submission.
        Parameters
        ----------
        tag : str
            The submission tag.
        user_tag : str
            The user tag of the user viewing the submission.
        decay_rate : float
            The decay rate for the view score to identify the most recent views. The default value is set to log(2)/(5 * 24), which corresponds to a half-life of 5 days.

        Returns
        -------
        bool
            True if the view was inserted successfully, False otherwise.
        """
        
      
        query = (
            "MATCH (submission:Submission {tag : $tag}) "
            "MERGE (vc:ViewCounter {submission_tag: $tag}) "
            "WITH submission, vc, "
            "CASE WHEN vc.lastUpdated IS NULL THEN 0 "
            "    ELSE (timestamp() - vc.lastUpdated) / 3600000.0 "
            "END AS hoursElapsed "
            "SET vc.count = coalesce(vc.count, 0) + 1, "
            "    vc.score = coalesce(vc.score, 0) * exp(-$decay_rate * hoursElapsed) + 1, "
            "    vc.lastUpdated = timestamp() "
            "MERGE (submission)-[:HAS_VIEW_COUNTER]->(vc) "
            "WITH submission "
            "MATCH (u:User {tag : $user_tag}) "
            "MERGE (u)-[r:VIEWED]->(submission) "
            "ON CREATE SET r.created_at = timestamp() "
            "WITH u "
            "MATCH (u)-[v:VIEWED]->(s:Submission {tag : $tag}) "
            "WITH v ORDER BY v.created_at DESC SKIP 20 " #make this a property to be defined. 
            "DELETE v "
            "RETURN true "
        )

        self._driver.execute_query(query, routing_="w", tag = tag, user_tag = user_tag, decay_rate = decay_rate)
        return True
    
     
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
        
        query = (
            "MATCH (submission:Submission {tag : $tag}) "
            "OPTIONAL MATCH (submission)-[:HAS_AIM]->(aim:ResearchAim) "
            "DETACH DELETE aim "
            "WITH submission "
            "CREATE (aim:ResearchAim {tag : randomUUID(), text : $research_aim}) "
            "MERGE (submission)-[:HAS_AIM]->(aim) "
            "WITH submission, aim "
            "MATCH (u:User {tag : $user_tag}) "
            "MERGE (u)-[r:CREATED]->(aim) "
            "SET r.created_at = timestamp() "
            "RETURN true "
        )

        self._driver.execute_query(query, routing_="w", tag=tag, research_aim=research_aim, user_tag=user_tag)
        return True
    
    def insert_protein_quantifications(
        self,
        tag: str,
        quantifications: List[ProteinGroupQuantificationModel],
        batch_size: int = 600,
        delete_if_exists: bool = False
        ) -> int:
        
        if delete_if_exists:
            if self.quantification_exists(tag, type="protein_groups"):
                query_delete = (
                    "MATCH (submission:Submission {tag : $tag})-[:HAS_SAMPLE]->(sample:Sample)-[q:QUANTIFIED]->(pg:ProteinGroup) "
                    "DELETE q "
                )
                self._driver.execute_query(query_delete, routing_="w", tag=tag)

        quantifications_data = [x.model_dump() for x in quantifications]
        total = 0

        query = """
        CALL () {
            MATCH (submission:Submission {tag: $tag})
            
            UNWIND $qs as q
            
            MATCH (sample:Sample {tag: q.sample_tag})<-[:HAS_SAMPLE]-(submission)
            MATCH (pg:ProteinGroup {tag: q.tag})

            CREATE (sample)-[r:QUANTIFIED]->(pg)
            SET r.value = q.value,
            r.created_at = timestamp()
            RETURN count(r) AS created
            
        } IN TRANSACTIONS OF 400 ROWS
        
        RETURN sum(created) AS total
        """
        with self._driver.session() as session:
            for i in range(0, len(quantifications_data), batch_size):
                batch = quantifications_data[i:i+batch_size]

                result = session.run(
                    query,
                    tag=tag,
                    qs=batch
                )

                record = result.single()
                total += record["total"] if record else 0

        return total
    


    def transform_quantification_to_zscore_along_samples(self,tag : str) -> bool:
        """
        Transforms the quantification values for a given sample in a submission to z-scores.
        """
        
        
        query = (
            "MATCH (submission:Submission {tag: $tag})-[:HAS_SAMPLE]->(sample:Sample) "
            "MATCH (sample)-[q:QUANTIFIED]->(pg:ProteinGroup) "

            "WITH sample, "
            "     avg(q.value) AS mean, "
            "     stDev(q.value) AS stdev, "
            "     collect(q) AS qs "
            "WHERE stdev > 0 "

            "UNWIND qs AS q "
            "SET q.z_score_sample = (q.value - mean) / stdev "

            "RETURN count(q) AS updated "
        )

        r = self._driver.execute_query(
            query,
            routing_="w",
            tag=tag,
            result_transformer_=Result.value
        )
        return r[0] if len(r) > 0 else 0


    def transform_quantification_to_zscore_along_protein_groups(self, tag : str) -> bool:
        """
        Transforms the quantification values for a given submission to z-scores along protein groups.
        """
        
        query = """MATCH (submission:Submission {tag: $tag})
                -[:HAS_SAMPLE]->(sample:Sample)
                -[q:QUANTIFIED]->(pg:ProteinGroup)
                WHERE coalesce(sample.excluded, false) = false AND coalesce(sample.lost, false) = false

                WITH pg, avg(q.value) AS mean, stDev(q.value) AS stdev
                WHERE stdev > 0

                MATCH (submission:Submission {tag: $tag})
                    -[:HAS_SAMPLE]->(sample:Sample)
                    -[q:QUANTIFIED]->(pg)

                WITH q, mean, stdev
                SET q.z_score_protein_group = (q.value - mean) / stdev

                RETURN count(q) AS updated """
        r = self._driver.execute_query(
            query,
            routing_="w",
            tag=tag,
            result_transformer_=Result.value
        )
        return r[0] if len(r) > 0 else 0

    def transform_quantification_to_log2(self, tag : str) -> bool:
        
        query = """
            MATCH (submission:Submission {tag: $tag})
            MATCH (submission)-[:HAS_SAMPLE]->(sample:Sample)-[q:QUANTIFIED]->(pg:ProteinGroup)
            WHERE coalesce(sample.excluded, false) = false AND coalesce(sample.lost, false) = false

            WITH submission, pg, avg(q.value) AS mean_log2

            MATCH (submission)-[:HAS_SAMPLE]->(sample:Sample)-[q:QUANTIFIED]->(pg)

            SET q.log2_fc_vs_mean = q.value - mean_log2

            RETURN count(q)
            """
        r = self._driver.execute_query(
            query,
            routing_="w",
            tag=tag,
            result_transformer_=Result.value
        )
        return r[0] if len(r) > 0 else 0


    def insert_precursor_quantifications(
        self,
        tag: str,
        quantifications: List[PrecursorQuantificationModel],
        batch_size: int = 600,
        transaction_batch_size: int = 400,
        delete_if_exists: bool = False
    ) -> int:
        """
        Inserts precursor quantifications for a given submission. The precursor must already
        exist in the database, quantifications for precursors that do not exist are skipped.
        The value is the log2 intensity of the precursor quantification.

        The input is chunked on the client side (batch_size) and each chunk is inserted using a
        CALL { ... } IN TRANSACTIONS subquery so that Neo4J commits the insert in smaller
        transactions (transaction_batch_size), avoiding memory errors for large inputs
        (e.g. 90K precursors per sample).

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
        if delete_if_exists:
            if self.quantification_exists(tag, type="precursors"):
                query_delete = (
                    "MATCH (submission:Submission {tag : $tag})-[:HAS_SAMPLE]->(sample:Sample)-[q:QUANTIFIED]->(p:Precursor) "
                    "DELETE q "
                )
                self._driver.execute_query(query_delete, routing_="w", tag=tag)

        quantifications_data = [x.model_dump() for x in quantifications]
        total = 0
        query = f"""
        CALL () {{
            MATCH (submission:Submission {{tag: $tag}})
            UNWIND $qs as q
            MATCH (sample:Sample {{tag: q.sample_tag}})<-[:HAS_SAMPLE]-(submission)
            MERGE (p:Precursor {{tag: q.tag}})
            MERGE (sample)-[r:QUANTIFIED]->(p)
            SET r.value = q.value,
                r.created_at = timestamp(),
                r.score = q.score,
                r.retention_time = CASE WHEN q.rt IS NOT NULL THEN q.rt ELSE r.retention_time END,
                r.ion_mobility = CASE WHEN q.im IS NOT NULL THEN q.im ELSE r.ion_mobility END,
                p.sequence = coalesce(p.sequence, q.tag),
                p.charge = coalesce(p.charge, q.charge)
            WITH p, q, r
            CALL (p, q) {{
                WITH p, q
                WHERE q.protein_group_tag IS NOT NULL
                MATCH (pg:ProteinGroup {{tag: q.protein_group_tag}})
                MERGE (pg)-[:HAS_PRECURSOR]->(p)
            }}
            RETURN count(r) AS created
        }} IN TRANSACTIONS OF {transaction_batch_size} ROWS
        RETURN sum(created) AS total
        """
        with self._driver.session() as session:
            for i in range(0, len(quantifications_data), batch_size):
                batch = quantifications_data[i:i+batch_size]
                result = session.run(
                    query,
                    tag=tag,
                    qs=batch
                )
                record = result.single()
                total += record["total"] if record else 0
        return total
    
    def get_views(self, tag : str) -> int:
        
        query = (
            "MATCH (submission:Submission {tag : $tag})-[:HAS_VIEW_COUNTER]->(vc:ViewCounter) "
            "RETURN vc.count "
        )

        r = self._driver.execute_query(query, routing_="r", tag=tag, result_transformer_=Result.value)
        return r[0] if len(r) > 0 else 0

    def get_view_score(self, tag : str) -> float:
        "For trending submissions"
        query = (
            "MATCH (submission:Submission {tag : $tag})-[:HAS_VIEW_COUNTER]->(vc:ViewCounter) "
            "RETURN vc.score "
        )

        r = self._driver.execute_query(query, routing_="r", tag=tag, result_transformer_=Result.value)
        return r[0] if len(r) > 0 else 0.0

    
    def insert_attributes(self, tag, traits : List[AttributeTree]) -> bool:
        """Inserts the dataset attributes for a submission. """
        
        if not self.exists(tag):  
            raise ValueError("Submission with this tag does not exist. Please create the submission first.")
        for attribute_tree in traits:
            for c in attribute_tree.children:
                #separate on first level children
                updated_tree = AttributeTree(tag = attribute_tree.tag, type = attribute_tree.type, value = attribute_tree.value, children = [c])
                
                self.insert_condition_application(tag = tag, attribute_tree = updated_tree) 
    
    def insert_condition_application(self, tag : str, attribute_tree : AttributeTree):
        """ Inserts a condition procedure into the database connect to a submission This indicates that all samples
        of the submission are affected by this condition. There are also ConditionApplication nodes that are connected to the samples via the 
        HAS_APPLICATION relationship and are manage by the Samples DB class. These are then specific for a given sample"""

        if not self.exists(tag):  
            raise ValueError("Submission with this tag does not exist. Please create the submission first.")
        submission_tag = tag        
        tag = self._condition_applications.insert(condition_application=attribute_tree) 
        if tag is None:
            # nothing to insert: the tree was empty after cleaning (e.g. an allow_input
            # attribute whose traits all have empty values) - skip it silently
            return
        
        query = (
            "MATCH (submission:Submission {tag : $submission_tag}) "
            "MATCH (ca:ConditionApplication {tag : $tag}) "
            "MERGE (submission)-[r:HAS_APPLICATION]->(ca) "
            "SET r.created_at = timestamp() "
        )
        self._driver.execute_query(query, submission_tag = submission_tag, tag = tag)

    def edit_condition_applications(self, tag: str, attribute_trees: List[AttributeTree]) -> bool:
        query = (
            "MATCH (submission:Submission {tag: $tag})-[r:HAS_APPLICATION]->(ca:ConditionApplication) "
            "DELETE r"
        )
        self._driver.execute_query(query, routing_="w", tag=tag)
        for attribute_tree in attribute_trees:
            for c in attribute_tree.children:
                #separate on first level children
                updated_tree = AttributeTree(tag = attribute_tree.tag, type = attribute_tree.type, value = attribute_tree.value, children = [c])
                self.insert_condition_application(tag = tag, attribute_tree = updated_tree) 
                
        return True

    def insert_comment(self, tag : str, comment : SubmissionCommentModel):
        ""         
        query = (
            "MATCH (submission:Submission {tag: $tag}) "
            "MATCH (user:User {tag: $user_tag}) "
            "CREATE (comment:Comment {tag: $comment_tag, content: $content, created_at: timestamp()}) "
            "MERGE (submission)-[:HAS]->(comment) "
            "MERGE (user)-[:CREATED]->(comment) "
        )
        self._driver.execute_query(
            query, routing_="w",
            tag=tag, user_tag=comment.user_tag, comment_tag=comment.tag, content=comment.content
        )
        
        if comment.response_to:
            reply_query = (
                "MATCH (child:Comment {tag: $child_tag}) "
                "MATCH (parent:Comment {tag: $parent_tag}) "
                "MERGE (child)-[:RESPONSE_TO]->(parent) "
            )
            self._driver.execute_query(reply_query, routing_="w", child_tag=comment.tag, parent_tag=comment.response_to)

    def get_comments(self, tag: str) -> List[SubmissionCommentModel]:
        "Returns the available comments for a given submission tag."
        query = (
            "MATCH (submission:Submission {tag: $tag})-[:HAS]->(comment:Comment)<-[:CREATED]-(u:User) "
            "OPTIONAL MATCH (comment)-[:RESPONSE_TO]->(parent:Comment) "
            "RETURN {user_tag: u.tag, created_at: comment.created_at, content: comment.content, tag: comment.tag, response_to: parent.tag} "
            "ORDER BY comment.created_at ASC"
        )
        r = self._driver.execute_query(query, tag = tag, result_transformer_=Result.value)
        return [SubmissionCommentModel(**c) for c in r ]
        
    def get(self, tag: str):
        return super().get(tag)

    
    def update_state(self, tag: str, new_state: SubmissionStatesEnums, user_tag : str) -> bool:
        "Updates the state of a submission."
        query = (
            "MATCH (submission:Submission {tag : $tag}) "
            "MATCH (newState:State {tag : $new_state}) "
            "CREATE (submission)-[r:IN_STATE]->(newState) "
            "SET r.created_at = timestamp(), r.user_tag = $user_tag "

        )
        
        try: 
            self._driver.execute_query(query, tag = tag, new_state = new_state, user_tag = user_tag)
        except Exception as e:
            print(e)
            return False 
        invalidate_all_cached_scopes()  # the published state affects the scope of every user
        return True 
    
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
        
        query = (
            "MATCH (submission:Submission {tag : $tag}) "
            "UNWIND $state_history as state_change "
            "MATCH (s:State {tag : state_change.state}) "
            "MERGE (submission)-[r:IN_STATE]->(s) "
            "SET r.created_at = state_change.created_at, r.user_tag = state_change.user_tag "
        )
        try: 
            self._driver.execute_query(query, tag = tag, state_history = state_history)
        except Exception as e:
            print(e)
            return False 
        return True 
    
    def set_state(self, tag: str, state: SubmissionStatesEnums, user_tag : str) -> bool:
        """Sets the state of a submission. If the state already exists, it is updated. 
        If the state does not exist, it is skipped and nothing happens.

        Parameters
        ----------
        tag : str
            The submission tag.
        state : SubmissionStatesEnums
            The new state of the submission.
        user_tag : str
            The user tag of the user who sets the state.

        Returns
        -------
        bool
            True if the state was set successfully, False otherwise.
        """
        return self.update_state(tag=tag, new_state=state, user_tag=user_tag)
    
    
    # def get_correlated_features(self, tags : List[str], 
    #                             feature_tag : str, 
    #                             filter_tag : str = None,  
    #                             direction : Literal["positive","negative","both"] = "both", 
    #                             limit : int = 20, 
    #                             min_data_points : int = 20):
    #     """Correlates a feature to all other features 
    #     by its feature_tag in the submissions given by 'tags' . 

    #     Parameters
    #     ----------
    #     tags : List[stt] - List of submissions 
    #     feature_tag : str
    #         the feature tag. 

    #     Returns
    #     -------
    #     pd.DataFrame
    #         Correlation analysis with the following columns
    #             - tag (str) - feature_tag that the given tag was correlated to 
    #             - pearson (float) - the pearson correlation coefficient 
    #             - N (int) - The number of data points used to calculate the statistics 
    #             - t (float) - The t-value
    #     """
    #     ## extend to multiple submission tags ? MATCH (submission:Submission )-[:HAS_SAMPLE]-(s:Sample) WHERE submission.tag in $submission_tags 
    #     query = (
    #         "MATCH (submission:Submission )-[:HAS_SAMPLE]-(s:Sample) WHERE submission.tag in $submission_tags "
    #         "MATCH (p_target:Protein {tag : $feature_tag})<-[rp1:QUANTIFIED]-(s:Sample)-[rp2:QUANTIFIED]->(p:Protein) "
    #     )
    #     if filter_tag is not None:
    #         query += "WHERE EXISTS {(p)-[:PART_OF]->(f:Filter {tag : $filter_tag})} "
    #     query += (
    #         "WITH collect(rp2.value) as x, collect(rp1.value) as y, p "
    #         "WITH apoc.coll.zip(x, y) AS pairs, apoc.coll.avg(x) AS meanX, apoc.coll.avg(y) AS meanY, x ,y, p "
    #         "WHERE size(x) > $min_data_points AND size(y) > $min_data_points "
    #         "WITH "
    #         "   [p IN pairs | (p[0] - meanX) * (p[1] - meanY)] AS products, "
    #         "   [v IN x | (v - meanX)^2] AS xSquaredDiffs, "
    #         "   [v IN y | (v - meanY)^2] AS ySquaredDiffs, p, size(pairs) as N "
    #         "WITH "
    #         "    apoc.coll.sum(products) / "
    #         "   (SQRT(apoc.coll.sum(xSquaredDiffs)) * SQRT(apoc.coll.sum(ySquaredDiffs))) AS pearson, p, N "
    #         "RETURN p.tag as tag, round(pearson,2) as pearson, N as N,  pearson * SQRT(N-2) / SQRT(1-pearson^2) as t " 
    #     )
    #     if direction == "both": 
    #         query += "ORDER BY abs(pearson) DESC LIMIT $limit "
    #     elif direction == "negative":
    #         query += "ORDER BY pearson ASC LIMIT $limit "
    #     elif direction == "positive":
    #         query += "ORDER BY pearson DESC LIMIT $limit "    
                
    #     r = self._driver.execute_query(query, 
    #                                    routing_="r", 
    #                                    result_transformer_=Result.to_df, 
    #                                    min_data_points = min_data_points, 
    #                                    filter_tag = filter_tag, 
    #                                    limit = limit, 
    #                                    feature_tag = feature_tag, 
    #                                    submission_tags = tags)
    #     return r 
    
    def quantification_exists(self, tag : str, type : Literal["proteins","protein_groups","precursors","any"] = "protein_groups") -> bool:
        """Checks if samples have quantification data for a given submission."""
        if type in ["proteins","protein_groups"]:
            query = (
                "MATCH (submission:Submission {tag : $tag})-[:HAS_SAMPLE]->(s:Sample)-[q:QUANTIFIED]->(p:Protein|ProteinGroup) "
                "RETURN count(q) > 0 "
            )
        elif type == "precursors":
            query = (
                "MATCH (submission:Submission {tag : $tag})-[:HAS_SAMPLE]->(s:Sample)-[q:QUANTIFIED]->(p:Precursor) "
                "RETURN count(q) > 0 "
            )
        elif type == "any":
            query = (
                "MATCH (submission:Submission {tag : $tag})-[:HAS_SAMPLE]->(s:Sample)-[q:QUANTIFIED]->(p:ProteinGroup|Precursor|Protein) "
                "RETURN count(q) > 0 "
            )
        r = self._driver.execute_query(query, routing_="r", tag = tag, result_transformer_=Result.value)
        return r[0] if len(r) > 0 else False
    
    def get_proteins_in_submission(self, tag: str) -> List[str]:
        """Returns a list of all protein tags that are quantified in the submission.

        Covers both quantification levels: direct sample->Protein QUANTIFIED
        edges and sample->ProteinGroup QUANTIFIED edges (whose proteins are
        resolved via HAS_PROTEINS). Without the ProteinGroup branch the result
        is empty for submissions quantified at protein group level.
        """
        query = (
            "MATCH (submission:Submission {tag : $tag})-[:HAS_SAMPLE]->(s:Sample)-[:QUANTIFIED]->(p:Protein) "
            "RETURN DISTINCT p.tag AS tag "
            "UNION "
            "MATCH (submission:Submission {tag : $tag})-[:HAS_SAMPLE]->(s:Sample)-[:QUANTIFIED]->(pg:ProteinGroup)-[:HAS_PROTEINS]->(p:Protein) "
            "RETURN DISTINCT p.tag AS tag "
        )
        r = self._driver.execute_query(query, routing_="r", tag = tag, result_transformer_=Result.value)
        return r
    
    def get_proteomes(self, tag : str) -> List[str]:
        query = (
            "MATCH (submission:Submission {tag : $tag})-[:HAS_APPLICATION]->(ca:ConditionApplication)-[:OF_ATTRIBUTE]->(a:Attribute {tag : 'att_proteome'}) "
            "MATCH (ca)-[:INSTANCE_OF]->(t:Trait)"
            "RETURN t.tag "
        )
        r = self._driver.execute_query(query, routing_="r", tag = tag, result_transformer_=Result.value)
        return r

    def get_tags_by_proteome(self, proteome_tag : str) -> List[str]:
        query = (
            "MATCH (submission:Submission)-[:HAS_APPLICATION]->(ca:ConditionApplication)-[:OF_ATTRIBUTE]->(a:Attribute {tag : 'att_proteome'}) "
            "MATCH (ca)-[:INSTANCE_OF]->(t:Trait {tag : $proteome_tag}) "
            "RETURN DISTINCT submission.tag "
        )
        r = self._driver.execute_query(query, routing_="r", proteome_tag = proteome_tag, result_transformer_=Result.value)
        return r

    def get_zscore_matrix(self, tag : str) -> pd.DataFrame:
        query = (
            "MATCH (submission:Submission {tag : $tag})-[:HAS_SAMPLE]->(sample:Sample)-[q:QUANTIFIED]->(f:Protein|ProteinGroup) "
            "WHERE coalesce(sample.excluded, false) = false AND coalesce(sample.lost, false) = false "
            "RETURN f.tag AS tag, sample.tag AS sample_tag, coalesce(q.z_score_sample, q.value) AS value "
        )
        r = self._driver.execute_query(query, routing_="r", tag = tag, result_transformer_=Result.to_df)
        if r.empty:
            return pd.DataFrame()
        r = r.drop_duplicates(subset=["tag", "sample_tag"])
        return r.pivot(index="tag", columns="sample_tag", values="value").astype(float)
    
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
        conditions, params = _build_stats_filter("s", user_tags, ca_tags, include_sample_ca, genotype_tags)
        if states is not None:
            conditions.append("EXISTS {(s)-[:IN_STATE]->(state:State) WHERE state.tag IN $states} ")
            params["states"] = states
        if years is not None:
            conditions.append("date(datetime({epochmillis: toInteger(s.created_at)})).year IN $years ")
            params["years"] = years
        query = "MATCH (s:Submission) "
        if len(conditions) > 0:
            query += "WHERE " + " AND ".join(conditions) + " "
        query += (
            "MATCH (s)-[:HAS_SAMPLE]->(sa:Sample)-[:QUANTIFIED]->(p:ProteinGroup) "
            "WITH s, count(DISTINCT p) AS pg "
            "RETURN date(datetime({epochmillis: toInteger(s.created_at)})).year AS year, sum(pg) AS protein_groups, count(s) AS submissions "
            "ORDER BY year"
        )
        return self._driver.execute_query(query, routing_="r", database_="neo4j", result_transformer_=Result.to_df, **params)

    def get_protein_group_quantification_count(self, user_tags : List[str] = None, ca_tags : List[str] = None, include_sample_ca : bool = False, genotype_tags : List[str] = None) -> pd.DataFrame:
        """Returns the number of protein group quantifications for each submission. 
        Neo4J implementation.  

        Returns
        -------
        pd.DataFrame
             A data frame with the following columns:
            ```
                - 'submission_tag' (str) : The submission tag
                - 'protein_group_quantification_count' (int) : The number of protein group quantifications for the submission
                - 'user_tag' (str) : The user tag of the creator of the submission
                - 'created_at' (float) : The creation date of the submission
            ```
            A dictionary with submission tags as keys and the number of protein group quantifications as values.
        """
        filter_conditions, filter_params = _build_stats_filter("submission", user_tags, ca_tags, include_sample_ca, genotype_tags)
        where_clause = ""
        if len(filter_conditions) > 0:
            where_clause = "WHERE " + " AND ".join(filter_conditions) + " "
        query = (
            "MATCH (u:User)-[:CREATED]->(submission:Submission)-[:HAS_SAMPLE]->(s:Sample)-[q:QUANTIFIED]->(p:ProteinGroup) "
            + where_clause +
            "RETURN submission.tag as submission_tag, count(DISTINCT p) as count, u.tag as user_tag, submission.created_at as created_at "
        )
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.to_df, **filter_params)
        return r
    
    def calculate_multiple_comparison_metrices(self, tag : str, batch_size : int = 300) -> bool:
        
        
        query = (
            "MATCH (submission:Submission {tag : $tag})-[:HAS_SAMPLE]->(s:Sample) "
            "WHERE coalesce(s.excluded, false) = false AND coalesce(s.lost, false) = false "
            "MATCH (s)-[q:QUANTIFIED]->(p:ProteinGroup) "
            "MATCH (s)-[:HAS_APPLICATION]->(ca:ConditionApplication)-[:OF_ATTRIBUTE]->(a:Attribute) "
            "WITH p, q, a, collect(ca.tag) as ca_tags, s "
            "RETURN p.tag as protein_group_tag, q.value as value, a.tag as attribute_tag, apoc.text.join(apoc.coll.sort(ca_tags), ',') as ca_tags, s.tag as sample_tag "
        )
        r_ca = self._driver.execute_query(query, routing_="r", result_transformer_=Result.to_df, tag = tag)
        
        if self.has_genotypes(tag = tag):
              
            query = (
                "MATCH (submission:Submission {tag : $tag})-[:HAS_SAMPLE]->(s:Sample) "
                "WHERE coalesce(s.excluded, false) = false AND coalesce(s.lost, false) = false "
                "MATCH (s)-[q:QUANTIFIED]->(p:ProteinGroup) "
                "MATCH (s)-[:HAS_GENOTYPE]->(g:Genotype) "
                "WITH p, q, collect(g.tag) as ca_tags, s "
                "RETURN p.tag as protein_group_tag, q.value as value, 'att_genotype' as attribute_tag, apoc.text.join(apoc.coll.sort(ca_tags), ',') as ca_tags, s.tag as sample_tag "
            )
        
            r_g = self._driver.execute_query(query, routing_="r", result_transformer_=Result.to_df, tag = tag)
            r_ca = pd.concat([r_ca, r_g], ignore_index=True)
        
        r_combined = build_combined_attribute_rows(df = r_ca)
        if not r_combined.empty:
            r_ca = pd.concat([r_ca, r_combined], ignore_index=True)

        df = FeatureRanking().compute_metrics(df = r_ca)
        df = df.replace([np.inf, -np.inf], np.nan)
        rows = df.to_dict("records")
        for i in range(0, len(rows), batch_size):
            batch = rows[i:i+batch_size]
            query = (
                "UNWIND $batch as row "
                "MATCH (p:ProteinGroup {tag : row.protein_group_tag}) "
                "MATCH (submission:Submission {tag : $tag}) "
                "MERGE (a:Attribute {tag : row.attribute_tag}) "
                "ON CREATE SET a.name = row.attribute_tag, a.combined = true "
                "MERGE (stats:Statistics {tag : 'stats_' + row.protein_group_tag + '_' + row.attribute_tag + '_' + $tag}) "
                "SET stats.F = row.F,"
                "stats.created_at = timestamp(),"
                "stats.p_value = row.p_value,"
                "stats.eta_squared = row.eta_squared,"
                "stats.cohen_f = row.cohen_f,"
                "stats.max_fc = row.max_fc,"
                "stats.FDR = row.FDR,"
                "stats.rank = row.rank,"
                "stats.std_means = row.std_means,"
                "stats.missingness = row.missingness,"
                "stats.n_groups = row.n_groups,"
                "stats.exclusively_ca_tags = row.exclusively_ca_tags, "
                "stats.score = row.score, "
                "stats.mean = row.mean, "
                "stats.quantified_in_samples = row.quantified_in_samples, "
                "stats.exclusively = row.exclusively "
                "WITH submission, stats, p, a, row "
                "MERGE (submission)-[:HAS_STATS]->(stats)-[:FOR_PROTEIN_GROUP]->(p) "
                "WITH p, row, a, stats "
                "MERGE (stats)-[:OF_ATTRIBUTE]->(a) "
                
            )
            r = self._driver.execute_query(query, routing_="w", batch = batch, tag = tag)
        
        
        return True
        
        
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
        
        query = (
            "MATCH (submission:Submission {tag : $tag})-[:HAS_STATS]->(stats:Statistics) "
            "DETACH DELETE stats "
        )
        
        try: 
            self._driver.execute_query(query, routing_="w", tag = tag)
        except Exception as e:
            print(e)
            return False 
        return True
    
    def get_mutli_comp_stats(self, tag : str, attribute_tag : str = None) -> pd.DataFrame:
        """Returns the multiple comparison statistics for a given submission tag. Neo4J implementation. 

        Parameters
        ----------
        tag : str
            The submission tag.

        Returns
        -------
        pd.DataFrame
            A data frame with the following columns:
            ```
                - 'protein_group_tag' (str) : The protein group tag
                - 'attribute_tag' (str) : The attribute tag
                - 'F' (float) : The F-value of the ANOVA test
                - 'p_value' (float) : The p-value of the ANOVA test
                - 'eta_squared' (float) : The eta squared value of the ANOVA test
                - 'cohen_f' (float) : The Cohen's f value of the ANOVA test
                - 'max_fc' (float) : The maximum fold change between groups
                - 'std_means' (float) : The standard deviation of the group means
                - 'missingness' (float) : The percentage of missing values for the protein group across all samples
                - 'n_groups' (int) : The number of groups compared in the ANOVA test
                - 'score' (float) : A combined score based on the other metrics for ranking purposes
                - 'mean' (float) : The mean quantification value across all samples for the protein group
                - 'quantified_in_samples' (int) : The number of samples in which the protein group is quantified
                - 'exclusively' (bool) : Whether the protein group is exclusively quantified in one group or not 
            ```
        """
        
        query = (
            "MATCH (submission:Submission {tag : $tag})-[:HAS_STATS]->(stats:Statistics)-[:FOR_PROTEIN_GROUP]->(p:ProteinGroup) "
            "MATCH (stats)-[:OF_ATTRIBUTE]->(a:Attribute) "
        )
        if attribute_tag is not None:
            query += "WHERE a.tag = $attribute_tag "
            
        query += ("RETURN p.tag as protein_group_tag, a.tag as attribute_tag,  stats.F as F, stats.p_value as p_value, stats.eta_squared as eta_squared, stats.cohen_f as cohen_f, stats.rank as rank, stats.FDR as FDR, "
                "stats.quantified_in_samples as quantified_in_samples, stats.max_fc as max_fc, stats.std_means as std_means, stats.missingness as missingness, stats.n_groups as n_groups, stats.score as score, stats.mean as mean, stats.exclusively as exclusively ")

        
        r = self._driver.execute_query(query, routing_="r", tag = tag, attribute_tag = attribute_tag, result_transformer_=Result.to_df)
        return r
    
    

    def insert_runlist(self, submission_tag: str, runlist: RunListModel, user_tag: str) -> bool:
        rl_tag = get_random_string(N=10)
        # deterministic run tags so that the linking queries below can match the exact Run node
        run_tag = lambda run: f"{rl_tag}-{run.measurement_index}"
        runs_payload = [{**r.model_dump(), "tag": run_tag(r)} for r in runlist.runs]
        
        # Build the Cypher query based on whether an instrument relationship should be created or not
        if runlist.instruments:
            # Query WITH instrument relationship
            query = (
                "MATCH (submission:Submission {tag: $submission_tag}) "
                "WITH submission "
                "MATCH (u:User {tag: $user_tag}) "
                "CREATE (rl:RunList {tag: $rl_tag, created_at: timestamp(), "
                "   submission_tag: $submission_tag, n_runs: $n_runs, n_plates: $n_plates, "
                "   scrambled: $scrambled, scrambled_across_plates: $scrambled_across_plates, "
                "   fractionated: $fractionated, n_fractions: $n_fractions, "
                "   aggregated_on: $aggregated_on, user_tag: $user_tag}) "
                "MERGE (submission)-[:HAS_RUNLIST]->(rl) "
                "MERGE (u)-[:CREATED]->(rl) "
                "WITH rl "
                "UNWIND $instrument_tags AS i_tag "
                "MATCH (inst:Trait {tag: i_tag}) "
                "MERGE (rl)-[:MEASURED_BY]->(inst) "
                "WITH DISTINCT rl "
                "UNWIND $runs AS run "
                "CREATE (r:Run {tag: run.tag, text: run.name, "
                "   measurement_index: run.measurement_index, "
                "   plate_index: run.plate_index, row_index: run.row_index, "
                "   column_index: run.column_index, position: run.position, "
                "   sample_index: run.sample_index, fraction_index: run.fraction_index, "
                "   qc_standard_tag: run.qc_standard_tag}) "
                "MERGE (rl)-[:HAS_RUN]->(r) "
            )
            params = {
                "submission_tag": submission_tag,
                "user_tag": user_tag,
                "rl_tag": rl_tag,
                "instrument_tags": [i["tag"] for i in runlist.instruments],
                "n_runs": runlist.n_runs,
                "n_plates": runlist.n_plates,
                "scrambled": runlist.scrambled,
                "scrambled_across_plates": runlist.scrambled_across_plates,
                "fractionated": runlist.fractionated,
                "n_fractions": runlist.n_fractions,
                "aggregated_on": runlist.aggregated_on,
                "runs": runs_payload
            }
        else:
            # Query WITHOUT instrument relationship
            query = (
                "MATCH (submission:Submission {tag: $submission_tag}) "
                "WITH submission "
                "MATCH (u:User {tag: $user_tag}) "
                "CREATE (rl:RunList {tag: $rl_tag, created_at: timestamp(), "
                "   submission_tag: $submission_tag, n_runs: $n_runs, n_plates: $n_plates, "
                "   scrambled: $scrambled, scrambled_across_plates: $scrambled_across_plates, "
                "   fractionated: $fractionated, n_fractions: $n_fractions, "
                "   aggregated_on: $aggregated_on, user_tag: $user_tag}) "
                "MERGE (submission)-[:HAS_RUNLIST]->(rl) "
                "MERGE (u)-[:CREATED]->(rl) "
                "WITH rl "
                "UNWIND $runs AS run "
                "CREATE (r:Run {tag: run.tag, text: run.name, "
                "   measurement_index: run.measurement_index, "
                "   plate_index: run.plate_index, row_index: run.row_index, "
                "   column_index: run.column_index, position: run.position, "
                "   sample_index: run.sample_index, fraction_index: run.fraction_index, "
                "   qc_standard_tag: run.qc_standard_tag}) "
                "MERGE (rl)-[:HAS_RUN]->(r) "
            )
            params = {
                "submission_tag": submission_tag,
                "user_tag": user_tag,
                "rl_tag": rl_tag,
                "n_runs": runlist.n_runs,
                "n_plates": runlist.n_plates,
                "scrambled": runlist.scrambled,
                "scrambled_across_plates": runlist.scrambled_across_plates,
                "fractionated": runlist.fractionated,
                "n_fractions": runlist.n_fractions,
                "aggregated_on": runlist.aggregated_on,
                "runs": runs_payload
            }
        
        self._driver.execute_query(query, routing_="w", **params)

        # Link runs to their physical plate, the well position is stored on the relationship
        plate_links = [
            {"run_tag": run_tag(r), "plate_tag": r.plate_tag, "row_index": r.row_index,
             "column_index": r.column_index, "position": r.position}
            for r in runlist.runs if r.plate_tag is not None
        ]
        if plate_links:
            query_plates = (
                "UNWIND $links AS link "
                "MATCH (:RunList {tag: $rl_tag})-[:HAS_RUN]->(r:Run {tag: link.run_tag}) "
                "MATCH (p:Plate {tag: link.plate_tag}) "
                "MERGE (r)-[o:ON_PLATE]->(p) "
                "SET o.row_index = link.row_index, o.column_index = link.column_index, "
                "    o.position = link.position "
            )
            self._driver.execute_query(query_plates, routing_="w", rl_tag=rl_tag, links=plate_links)

        # Link QC runs to their QC standard
        qc_links = [
            {"run_tag": run_tag(r), "qc_standard_tag": r.qc_standard_tag}
            for r in runlist.runs if r.qc_standard_tag is not None
        ]
        if qc_links:
            query_qc = (
                "UNWIND $links AS link "
                "MATCH (:RunList {tag: $rl_tag})-[:HAS_RUN]->(r:Run {tag: link.run_tag}) "
                "MATCH (std:QCStandard {tag: link.qc_standard_tag}) "
                "MERGE (r)-[:USES_STANDARD]->(std) "
            )
            self._driver.execute_query(query_qc, routing_="w", rl_tag=rl_tag, links=qc_links)
        
        # Link each Run to its Sample via sample_index (pooled runs have no sample_index and are skipped here)
        query_measures = (
            "MATCH (submission:Submission {tag: $submission_tag})-[:HAS_RUNLIST]->(rl:RunList {tag: $rl_tag}) "
            "MATCH (rl)-[:HAS_RUN]->(r:Run) "
            "MATCH (submission)-[:HAS_SAMPLE]->(s:Sample {sample_index: r.sample_index}) "
            "MERGE (r)-[:MEASURES]->(s) "
        )
        self._driver.execute_query(
            query_measures, routing_="w",
            submission_tag=submission_tag,
            rl_tag=rl_tag
        )

        # For pooled runs, also link aggregated samples
        pooled_runs = [r for r in runlist.runs if len(r.aggregated_samples) > 0]
        if pooled_runs:
            query_pooled = (
                "MATCH (submission:Submission {tag: $submission_tag})-[:HAS_RUNLIST]->(rl:RunList {tag: $rl_tag}) "
                "MATCH (rl)-[:HAS_RUN]->(r:Run {tag: $run_tag}) "
                "UNWIND $sample_indices AS sample_index "
                "MATCH (submission)-[:HAS_SAMPLE]->(s:Sample {sample_index: sample_index}) "
                "MERGE (r)-[:MEASURES]->(s) "
            )
            for run in pooled_runs:
                self._driver.execute_query(
                    query_pooled, routing_="w",
                    submission_tag=submission_tag,
                    rl_tag=rl_tag,
                    run_tag=run_tag(run),
                    sample_indices=run.aggregated_samples
                )

        return rl_tag

    def transform_legacy_runlist_properties(self, submission_tag: str) -> None:
        """Renames the legacy dataset_label property of RunList nodes to submission_tag."""
        query = (
            "MATCH (:Submission {tag: $tag})-[:HAS_RUNLIST]->(rl:RunList) "
            "WHERE rl.submission_tag IS NULL AND rl.dataset_label IS NOT NULL "
            "SET rl.submission_tag = rl.dataset_label "
            "REMOVE rl.dataset_label "
        )
        self._driver.execute_query(query, routing_="w", tag=submission_tag)

    @staticmethod
    def _run_from_db(run: dict) -> AnalyticRunModel:
        d = dict(run)
        sample_tags = d.pop("sample_tags", None) or []
        return AnalyticRunModel(
            **{**d, "name": d.get("text") or d.get("name"),
               "sample_tag": ", ".join(sample_tags) if sample_tags else None},
            aggregated_samples=[]
        )

    def get_runlist(self, submission_tag: str, rl_tag: str) -> Optional[RunListModel]: 
        self.transform_legacy_runlist_properties(submission_tag)
        query = (
            "MATCH (:Submission {tag: $tag})-[:HAS_RUNLIST]->(rl:RunList {tag: $rl_tag}) "
            "MATCH (rl)-[:HAS_RUN]->(r:Run) "
            "OPTIONAL MATCH (u:User)-[:CREATED]->(rl) "
            "RETURN rl{.*, user_tag: u.tag, "
            "   instruments: [(rl)-[:MEASURED_BY]->(i:Trait) | {tag: i.tag, text: i.text}], "
            "   submission_tag: coalesce(rl.submission_tag, rl.dataset_label, $tag)} as rl, "
            "   collect(r{.*, position: coalesce(r.position, ''), replicate : [(r)-[:MEASURES]->(s:Sample) | s.replicate][0], sample_tags : [(r)-[:MEASURES]->(s:Sample) | s.tag], plate_tag: [(r)-[:ON_PLATE]->(p:Plate) | p.tag][0], "
            "             plate_name: [(r)-[:ON_PLATE]->(p:Plate) | p.name][0]}) as runs "
        )
        r = self._driver.execute_query(query, tag=submission_tag, rl_tag=rl_tag, result_transformer_=Result.data)
        if not r:
            return None
        row = r[0]
        runs = sorted(
            [self._run_from_db(run) for run in row["runs"]],
            key=lambda x: x.measurement_index
        )
        return RunListModel(**row["rl"], runs=runs)

    def list_runlists(self, submission_tag: str) -> List[RunListModel]: 
        self.transform_legacy_runlist_properties(submission_tag)
        query = (
            "MATCH (:Submission {tag: $tag})-[:HAS_RUNLIST]->(rl:RunList) "
            "MATCH (rl)-[:HAS_RUN]->(r:Run) "
            "OPTIONAL MATCH (u:User)-[:CREATED]->(rl) "
            "RETURN rl{.*, user_tag: u.tag, "
            "   instruments: [(rl)-[:MEASURED_BY]->(i:Trait) | {tag: i.tag, text: i.text}], "
            "   submission_tag: coalesce(rl.submission_tag, rl.dataset_label, $tag)} as rl, "
            "   collect(r{.*, position: coalesce(r.position, ''), replicate : [(r)-[:MEASURES]->(s:Sample) | s.replicate][0], sample_tags : [(r)-[:MEASURES]->(s:Sample) | s.tag], plate_tag: [(r)-[:ON_PLATE]->(p:Plate) | p.tag][0], "
            "             plate_name: [(r)-[:ON_PLATE]->(p:Plate) | p.name][0]}) as runs "
            "ORDER BY rl.created_at DESC "
        )
        r = self._driver.execute_query(query, tag=submission_tag, result_transformer_=Result.data)
        runlists = []
        for row in r:
            runs = sorted(
                [self._run_from_db(run) for run in row["runs"]],
                key=lambda x: x.measurement_index
            )
            runlists.append(RunListModel(**row["rl"], runs=runs))
        return runlists

    def delete_runlist(self, submission_tag: str, rl_tag: str) -> bool:  
        query = (
            "MATCH (:Submission {tag: $tag})-[:HAS_RUNLIST]->(rl:RunList {tag: $rl_tag}) "
            "OPTIONAL MATCH (rl)-[:HAS_RUN]->(r:Run) "
            "DETACH DELETE r, rl "
        )
        try:
            self._driver.execute_query(query, routing_="w", tag=submission_tag, rl_tag=rl_tag)
            return True
        except Exception as e:
            print(e)
            return False
    
    def get_stats_outdated(self, tag: str) -> bool:
        "Checks if the cached statistics for this submission are outdated (e.g. due to sample exclusion changes)."
        query = (
            "MATCH (submission:Submission {tag: $tag}) "
            "RETURN coalesce(submission.stats_outdated, false) "
        )
        r = self._driver.execute_query(query, routing_="r", tag=tag, result_transformer_=Result.value)
        return r[0] if len(r) > 0 else False

    def clear_stats_outdated(self, tag: str) -> bool:
        "Clears the stats-outdated flag for a submission after recalculation."
        query = (
            "MATCH (submission:Submission {tag: $tag}) "
            "SET submission.stats_outdated = false "
            "RETURN true "
        )
        r = self._driver.execute_query(query, routing_="w", tag=tag, result_transformer_=Result.value)
        return r[0] if len(r) > 0 else False
    
    def update_owner(self, tag: str, user_tag: str, add_prev_user_to_collaborators: bool = False) -> bool:
        "Replaces the creator of a submission with a different user. If the new owner was previously a collaborator, that collaborator edge is removed."
        query = (
            "MATCH (submission:Submission {tag : $tag}) "
            "OPTIONAL MATCH (old_owner:User)-[old_r:CREATED]->(submission) "
        )
        if add_prev_user_to_collaborators:
            query += (
                "FOREACH (_ IN CASE WHEN old_owner IS NOT NULL THEN [1] ELSE [] END | "
                "  MERGE (old_owner)-[:COLLABORATES]->(submission) "
                ") "
            )
        query += (
            "DELETE old_r "
            "WITH submission "
            "MATCH (new_owner:User {tag : $user_tag}) "
            "OPTIONAL MATCH (new_owner)-[stale_collab:COLLABORATES]->(submission) "
            "DELETE stale_collab "
            "WITH submission, new_owner "
            "MERGE (new_owner)-[r:CREATED]->(submission) "
            "SET r.created_at = timestamp() "
            "RETURN true "
        )
        r = self._driver.execute_query(query, routing_="w", tag=tag, user_tag=user_tag, result_transformer_=Result.value)
        invalidate_cached_scope(user_tag)
        if not add_prev_user_to_collaborators:
            # the previous owner may lose access if no other membership grants it
            prev = self.get_creator(tag)
            if prev is not None:
                invalidate_cached_scope(prev)
        return r[0] if len(r) > 0 else False


    def set_collaborators(self, tag: str, collaborator_tags: List[str], replace: bool = True) -> bool:
        "Sets, extends, or clears the collaborators of a submission."
        query = "MATCH (submission:Submission {tag : $tag}) "
        if replace:
            query += (
                "OPTIONAL MATCH (old:User)-[old_r:COLLABORATES]->(submission) "
                "DELETE old_r "
                "WITH submission "
            )
        if len(collaborator_tags) == 0:
            query += "RETURN true "
            r = self._driver.execute_query(query, routing_="w", tag=tag, result_transformer_=Result.value)
            for collaborator_tag in collaborator_tags:
                invalidate_cached_scope(collaborator_tag)
            return r[0] if len(r) > 0 else False

        query += (
            "UNWIND $collaborator_tags as collaborator_tag "
            "MATCH (c:User {tag : collaborator_tag}) "
            "MERGE (c)-[r:COLLABORATES]->(submission) "
            "SET r.created_at = timestamp() "
            "WITH c, r, submission "
            "OPTIONAL MATCH (c)-[v:VIEWER]->(submission) "
            "DELETE v "
            "RETURN true "
        )
        r = self._driver.execute_query(query, routing_="w", tag=tag, collaborator_tags=collaborator_tags, result_transformer_=Result.value)
        for collaborator_tag in collaborator_tags:
            invalidate_cached_scope(collaborator_tag)
        return len(r) > 0
    
    def get_collaborator_tags(self, tag: str) -> List[str]:
        "Returns the user tags of the collaborators of the submission."
        query = (
            "MATCH (u:User)-[:COLLABORATES]->(s:Submission {tag : $tag}) "
            "RETURN u.tag ORDER BY u.tag "
        )
        r = self._driver.execute_query(query, routing_="r", tag=tag, result_transformer_=Result.value)
        return r

    def get_viewer_tags(self, tag: str) -> List[str]:
        "Returns the user tags of the read-only viewers of the submission (granted via explore access requests)."
        query = (
            "MATCH (u:User)-[:VIEWER]->(s:Submission {tag : $tag}) "
            "RETURN u.tag ORDER BY u.tag "
        )
        r = self._driver.execute_query(query, routing_="r", tag=tag, result_transformer_=Result.value)
        return r

    def remove_collaborator(self, tag: str, user_tag: str) -> bool:
        "Removes the access (COLLABORATES and VIEWER edges) of the given user for the submission. Returns False when the user had no access."
        query = (
            "MATCH (s:Submission {tag : $tag}) "
            "MATCH (u:User {tag : $user_tag})-[access:COLLABORATES|VIEWER]->(s) "
            "DELETE access "
            "RETURN count(access) AS removed "
        )
        r = self._driver.execute_query(query, routing_="w", tag=tag, user_tag=user_tag, result_transformer_=Result.data)
        invalidate_cached_scope(user_tag)
        return len(r) > 0 and r[0].get("removed", 0) > 0

    def get_tags_since(self, since : float = None) -> List[Dict]:
        """Returns the tags and created_at timestamps of all submissions that
        were created at or after the given timestamp. If since is None, all
        submissions are returned."""
        query = (
            "MATCH (s:Submission) "
            "WHERE $since IS NULL OR s.created_at >= $since "
            "RETURN s.tag AS tag, s.created_at AS created_at "
            "ORDER BY s.created_at ASC "
        )
        return self._driver.execute_query(query, routing_="r", since=since, result_transformer_=Result.data)

class Neo4JSubmissionFilter(SubmissionFilterABC):
    def __init__(self, driver : Driver, users : UserABC, research_groups : ResearchGroupABC, consortiums : ConsortiumABC = None) -> None:
        
        self._driver = driver
        self._factory = Neo4JFactory(driver=driver)
        self._users = users
        self._research_groups = research_groups
        self._consortiums = consortiums
        
    def _add_limit(self, query : str, limit : int = None):
        ""
        if limit is not None : query += "LIMIT $limit "
        return query 
        
    
    def get_all_tags(self, limit : int = None, ordered : bool = True)->List[str]:
        """Returns all submission tags in the database.
        
        Parameters
        ----------
        limit : int, optional
            The maximum number of tags to return, by default None
        ordered : bool, optional
            If True, the tags are ordered by the creation date of the submission, by default True

        Returns
        -------
        List[str]
            A list of submission tags.
        """ 
        query = (
                "MATCH (submission:Submission) "
                "RETURN submission.tag "
            )
        if ordered:
            query += "ORDER BY submission.created_at DESC "
        
        query = self._add_limit(query,limit)
        r = self._driver.execute_query(query, routing_="r",limit=limit, result_transformer_=Result.value)
        return r
    
    def get_counts(self, tags : List[str] = None, by : Literal["user","state","attribute","attribute_value","research_group"] = "state") -> pd.DataFrame:
        """Counts the submissions and groups them from the Neo4j database. 

        Parameters
        ----------
        tags : List[str], optional
            The submission tags to use, if None all tags in the database are used, by default None
        by : Literal[&quot;user&quot;,&quot;state&quot;,&quot;attribute&quot;,&quot;attribute_value&quot;], optional
            count the submissions by the given property, by default "state"

        Returns
        -------
        pd.DataFrame
            _description_
        """
        if by == "user":
            query = ("MATCH (n:User) "
                     "MATCH (n)-[:CREATED]->(submission:Submission) ")
        elif by == "state":
            query = ("MATCH (n:State) "
                     "MATCH (n)<-[:IN_STATE]-(submission:Submission) ")
        elif by == "attribute":
            query = ("MATCH (n:Attribute) "
                     "MATCH (n)<-[:HAS_VALUES_FOR_ATTRIBUTE]-(submission:Submission) ")
        elif by == "attribute_value":
            query = ("MATCH (n:Trait) "
                     "MATCH (n)<-[:HAS_TRAIT]-(submission:Submission) ")
        elif by == "research_group":
            query = ("MATCH (n:ResearchGroup) "
                     "MATCH (n)<-[:MEMBER_OF]-(:User)-[:CREATED]->(submission:Submission) ")
        if tags is not None:
            query += "WHERE submission.tag in $tags "
            
        query += "RETURN n.tag as tag, count(submission) as count, collect(submission.tag) as tags "
        
        submission_counts = self._driver.execute_query(query, tags = tags, routing_="r",database_="neo4j",result_transformer_=Result.to_df)
        return submission_counts.set_index("tag")
    def get_counts_by_state(self, user_tags : List[str] = None, ca_tags : List[str] = None, include_sample_ca : bool = False, genotype_tags : List[str] = None) -> pd.DataFrame:
        """Counts the submissions grouped by their current (latest) state.
        All filters are optional; None or empty lists mean no filtering.

        Returns
        -------
        pd.DataFrame
            One row per state with the columns 'state_tag' and 'value'.
        """
        conditions, params = _build_stats_filter("s", user_tags, ca_tags, include_sample_ca, genotype_tags)
        query = (
            "MATCH (s:Submission)-[r:IN_STATE]->(st:State) "
            "WHERE r.created_at IS NOT NULL "
        )
        if len(conditions) > 0:
            query += "AND " + " AND ".join(conditions) + " "
        query += (
            "WITH s, r, st ORDER BY r.created_at DESC "
            "WITH s, collect(st.tag)[0] AS state_tag "
            "RETURN state_tag, count(s) AS value "
            "ORDER BY state_tag"
        )
        return self._driver.execute_query(query, routing_="r", database_="neo4j", result_transformer_=Result.to_df, **params)

    def get_counts_by_year(self, by : Literal["research_group","user","trait"] = "research_group", entity : Literal["submission","sample"] = "submission", years : List[int] = None, states : List[SubmissionStatesEnums] = None, research_group_tags : List[str] = None, attribute_tag : str = None, group_entity : Literal["trait","condition_application"] = "trait", user_tags : List[str] = None, ca_tags : List[str] = None, include_sample_ca : bool = False, genotype_tags : List[str] = None) -> pd.DataFrame:
        """Counts the submissions or samples and groups them by the given property and the calendar year derived from the submission's created_at. 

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
        """
        conditions = []
        params = dict(years=years, states=states, research_group_tags=research_group_tags, attribute_tag=attribute_tag)
        filter_conditions, filter_params = _build_stats_filter("s", user_tags, ca_tags, include_sample_ca, genotype_tags)
        conditions.extend(filter_conditions)
        params.update(filter_params)
        if by in ("research_group", "user"):
            group_name = "rg.text" if by == "research_group" else "u.firstname + ' ' + u.lastname"
            query = (
                "MATCH (rg:ResearchGroup)<-[:MEMBER_OF]-(u:User)-[:CREATED]->(s:Submission) "
            )
            if entity == "sample":
                query += "MATCH (s)-[:HAS_SAMPLE]->(sa:Sample) "
            if research_group_tags is not None:
                conditions.append("rg.tag IN $research_group_tags ")
        elif by == "trait":
            if entity == "sample":
                raise ValueError("Counting samples by trait is not supported.")
            if group_entity == "trait":
                group_name = "t.tag"
            elif group_entity == "condition_application":
                group_name = "ca.tag"
            else:
                raise ValueError(f"Unsupported group_entity: {group_entity}")
            query = (
                "MATCH (s:Submission)-[:HAS_APPLICATION]->(ca:ConditionApplication)-[:INSTANCE_OF]->(t:Trait) "
                "MATCH (ca)-[:OF_ATTRIBUTE]->(a:Attribute) "
            )
            if attribute_tag is not None:
                conditions.append("a.tag = $attribute_tag ")
        else:
            raise ValueError(f"Unsupported grouping: {by}")
        if states is not None:
            conditions.append("EXISTS {(s)-[:IN_STATE]->(state:State) WHERE state.tag IN $states} ")
        if years is not None:
            conditions.append("date(datetime({epochmillis: toInteger(s.created_at)})).year IN $years ")
        if len(conditions) > 0:
            query += "WHERE " + "AND ".join(conditions)
        counted = "DISTINCT sa" if entity == "sample" else "DISTINCT s"
        query += (
            f"RETURN {group_name} AS group, date(datetime({{epochmillis: toInteger(s.created_at)}})).year AS year, count({counted}) AS value "
            "ORDER BY year, group"
        )
        return self._driver.execute_query(query, routing_="r", database_="neo4j", result_transformer_=Result.to_df, **params)

    def get_quantiles_by_year(self, metric : Literal["duration", "samples_per_submission"] = "duration", state_01 : SubmissionStatesEnums = SubmissionStatesEnums.SUBMITTED, state_02 : SubmissionStatesEnums = SubmissionStatesEnums.DONE, years : List[int] = None, states : List[SubmissionStatesEnums] = None, user_tags : List[str] = None, ca_tags : List[str] = None, include_sample_ca : bool = False, genotype_tags : List[str] = None) -> pd.DataFrame:
        """
        Returns one quantile summary row per calendar year (derived from the submission's created_at)
        for the given metric. For metric = "duration" the value is the duration in milliseconds
        between the two given states (same computation as get_durations_between_states), for
        metric = "samples_per_submission" it is the number of samples of the submission.

        Returns
        -------
        pd.DataFrame
            One row per year with the columns 'year', 'min', 'q25', 'median', 'q75', 'max' and 'N'.
        """
        if metric == "duration":
            query = (
                "MATCH (s2:State {tag : $state_02})<-[r2:IN_STATE]-(s:Submission)-[r1:IN_STATE]->(s1:State {tag : $state_01}) "
                "WITH s, r1, r2, (r2.created_at - r1.created_at) AS value "
                "ORDER BY s.tag, value DESC "
                "WITH s, collect(value)[0] AS value "
            )
        elif metric == "samples_per_submission":
            query = (
                "MATCH (s:Submission) "
                "OPTIONAL MATCH (s)-[:HAS_SAMPLE]->(sa:Sample) "
                "WITH s, count(sa) AS value "
            )
        else:
            raise ValueError(f"Unsupported metric: {metric}")
        conditions = []
        filter_conditions, filter_params = _build_stats_filter("s", user_tags, ca_tags, include_sample_ca, genotype_tags)
        conditions.extend(filter_conditions)
        if states is not None:
            conditions.append("EXISTS {(s)-[:IN_STATE]->(state:State) WHERE state.tag IN $states} ")
        if years is not None:
            conditions.append("date(datetime({epochmillis: toInteger(s.created_at)})).year IN $years ")
        if len(conditions) > 0:
            query += "WHERE " + "AND ".join(conditions)
        query += (
            "WITH date(datetime({epochmillis: toInteger(s.created_at)})).year AS year, value "
            "RETURN year, min(value) AS min, percentileCont(value, 0.25) AS q25, "
            "percentileCont(value, 0.5) AS median, percentileCont(value, 0.75) AS q75, "
            "max(value) AS max, count(value) AS N "
            "ORDER BY year"
        )
        params = dict(state_01=state_01, state_02=state_02, years=years, states=states)
        params.update(filter_params)
        return self._driver.execute_query(query, routing_="r", database_="neo4j", result_transformer_=Result.to_df, **params)
    
    
    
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
        query = (
            "MATCH (submission:Submission)-[:HAS_VIEW_COUNTER]->(vc:ViewCounter) WHERE vc.score IS NOT NULL "
            f"{'AND submission.tag IN $tags ' if tags is not None else ''}"
            "RETURN submission.tag ORDER BY vc.score DESC "
            "LIMIT $limit"
        )
        
        r = self._driver.execute_query(query, tags = tags, limit = limit, routing_="r", database_="neo4j", result_transformer_=Result.value)
        return r
    
    @staticmethod
    def _reorder_groups_by_input(groups : Dict, tags : List[str] = None) -> Dict:
        """Restores the order of the given tags within each group. The group_by_*
        queries sort by creation date, which would otherwise discard the ordering
        established by a preceding sort step (e.g. sort_by_samples or sort_by_views)."""
        if tags is None:
            return groups
        rank = {tag : index for index, tag in enumerate(tags)}
        return {
            key : sorted(value, key = lambda tag : rank.get(tag, len(rank)))
            for key, value in groups.items()
        }

    def group_by_state(self, tags : List[str] = None) -> Dict[str|int, List[str]]:
        """Groups the submissions by their state and returns the counts of each state.

        Parameters
        ----------
        tags : List[str]
            The submission tags to use. If None, all tags in the database are used.
            If tags is an empty list, an empty dictionary is returned.

        Returns
        -------
        Dict[str, List[str]]
            A dictionary with the state tag as key and a list of submission tags as value.
            The keys are the state tags and the values are lists of submission tags.
            If no submissions are found, an empty dictionary is returned.
            
        Raises
        ------
        TypeError
            If the tags parameter is not a list of strings or None.
        """
        
        if tags is not None and not isinstance(tags, list):
            raise TypeError("The tags parameter must be a list of strings or None.")
        elif tags is not None and len(tags) == 0:
            tags = None   
        
        query = "MATCH (submission:Submission) "
        
        if tags is not None:
            query += "WHERE submission.tag in $tags "
        
        query += (
            "MATCH (submission)-[r:IN_STATE]->(state:State) "
            "WHERE r.created_at IS NOT NULL "
            "WITH submission, state, r "
            "ORDER BY r.created_at DESC "
    
            "WITH submission,  "
            "   collect({state: state.tag, r: r}) AS rels "

            "WITH head(rels) AS latest, submission "        
            "ORDER BY submission.created_at DESC "

            "WITH latest.state AS state_tag, submission "
            "ORDER BY submission.created_at DESC "

            "RETURN state_tag, "
            "       collect(submission.tag) AS submission_tags "
        )

        r = self._driver.execute_query(query, tags = tags, routing_="r", database_="neo4j", result_transformer_=Result.data)
        return self._reorder_groups_by_input(dict((ri.get("state_tag"),ri.get("submission_tags")) for ri in r), tags)
    
    def group_by_user(self, tags = None) -> Dict[str, List[str]]:
        """Groups the submissions by their creator user and returns the counts of each user.

        Parameters
        ----------
        tags : List[str]
            The submission tags to use. If None, all tags in the database are used.
            If tags is an empty list, all tags in the database are used.

        Returns
        -------
        Dict[str, List[str]]
            A dictionary with the user tag as key and a list of submission tags as value.
            The keys are the user tags and the values are lists of submission tags.
            If no submissions are found, an empty dictionary is returned.
            
        Raises
        ------
        TypeError
            If the tags parameter is not a list of strings or None.
        """
        
        if tags is not None and not isinstance(tags, list):
            raise TypeError("The tags parameter must be a list of strings or None.")
        elif tags is not None and len(tags) == 0:
            tags = None
        
        query = "MATCH (u:User)-[:CREATED]->(submission:Submission) "
        
        if tags is not None:
            query += "WHERE submission.tag in $tags "
        query += "ORDER BY submission.created_at DESC "
        query += "RETURN u.tag AS user_tag, collect(submission.tag) AS submission_tags "

        r = self._driver.execute_query(query, tags = tags, routing_="r", database_="neo4j", result_transformer_=Result.data)
        return self._reorder_groups_by_input(dict((ri.get("user_tag"),ri.get("submission_tags")) for ri in r), tags)
    

    def group_by_research_group(self, tags = None) -> Dict[str, List[str]]:
        """Groups the submissions by the research group of their creator and returns the tags of each group.

        Parameters
        ----------
        tags : List[str]
            The submission tags to use. If None, all tags in the database are used.
            If tags is an empty list, all tags in the database are used.

        Returns
        -------
        Dict[str, List[str]]
            A dictionary with the research group tag as key and a list of submission tags as value.
            If no submissions are found, an empty dictionary is returned.

        Raises
        ------
        TypeError
            If the tags parameter is not a list of strings or None.
        """

        if tags is not None and not isinstance(tags, list):
            raise TypeError("The tags parameter must be a list of strings or None.")
        elif tags is not None and len(tags) == 0:
            tags = None

        query = "MATCH (rg:ResearchGroup)<-[:MEMBER_OF]-(u:User)-[:CREATED]->(submission:Submission) "

        if tags is not None:
            query += "WHERE submission.tag in $tags "
        query += "ORDER BY submission.created_at DESC "
        query += "RETURN rg.tag AS research_group_tag, collect(submission.tag) AS submission_tags "

        r = self._driver.execute_query(query, tags = tags, routing_="r", database_="neo4j", result_transformer_=Result.data)
        return self._reorder_groups_by_input(dict((ri.get("research_group_tag"),ri.get("submission_tags")) for ri in r), tags)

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
        
        if tags is not None and not isinstance(tags, list):
            raise TypeError("The tags parameter must be a list of strings or None.")
        elif tags is not None and len(tags) == 0:
            tags = None
        
        query = "MATCH (submission:Submission) "
        
        if tags is not None:
            query += "WHERE submission.tag in $tags "
        query += """
                WITH
                    datetime({epochMillis: toInteger(submission.created_at)}) AS created_dt,
                    submission

                WITH
                    toString(created_dt.year) + '-' +
                    right('00' + toString(created_dt.month), 2) AS date_group,
                    submission

                RETURN
                    date_group,
                    collect(submission.tag) AS submission_tags,
                    count(*) AS submissions_count
                ORDER BY date_group DESC
                """
        r = self._driver.execute_query(query, tags = tags, routing_="r", database_="neo4j", result_transformer_=Result.data)
        return self._reorder_groups_by_input(dict((ri.get("date_group"),ri.get("submission_tags")) for ri in r), tags)


    def filter_by_trait_tags(self, trait_tags : List[str], submission_tags : List[str] = None, limit : int = None, ordered : bool = True) -> List[str]:
        ""
        query = (
            "MATCH (submission:Submission)-[:HAS_TRAIT]->(t:Trait) "
            f"{'WHERE submission.tag in $submission_tags' if submission_tags is not None else ''} " 
            "WITH submission, COLLECT(DISTINCT t.tag) AS trait_tags "
            "WHERE ALL(trait_tag IN $trait_tags WHERE trait_tag in trait_tags) "
            "RETURN DISTINCT submission.tag "
        )
        query = self._add_limit(query,limit)
        if ordered:
            query += "ORDER BY submission.created_at DESC "
        r = self._driver.execute_query(query, trait_tags = trait_tags, submission_tags = submission_tags, limit = limit, result_transformer_=Result.value)

        return r

    
    def filter_by_genotype_tags(self, genotype_tag : List[str], submission_tags : List[str] = None, limit : int = None, ordered : bool = True) -> List[str]:
        """Filters submissions by genotype tags through the Sample relationship."""
        query = (
            "MATCH (submission:Submission)-[:HAS_SAMPLE]->(s:Sample)-[:HAS_GENOTYPE]->(g:Genotype) "
            f"{'WHERE submission.tag in $submission_tags' if submission_tags is not None else ''} "
            "WITH submission, COLLECT(DISTINCT g.tag) AS genotype_tags "
            "WHERE ALL(genotype_tag IN $genotype_tag WHERE genotype_tag IN genotype_tags) "
            "WITH DISTINCT submission "
        )

        if ordered:
            query += "ORDER BY submission.created_at DESC "

        query += "RETURN submission.tag "

        query = self._add_limit(query, limit)
        r,_,_ = self._driver.execute_query(query, genotype_tag=genotype_tag, submission_tags = submission_tags, limit = limit)
        
        return [ri.value() for ri in r]

    def filter_by_user(self, user_tags : List[str], submission_tags : List[str] = None, role : Literal["creator", "collaborator", "any"] = "any", limit : int = None, ordered : bool = True) -> List[str]:
        ""
        rel = {
            "creator": "CREATED",
            "collaborator": "COLLABORATES",
            "viewer": "VIEWER",
            "any": "CREATED|COLLABORATES|VIEWER",
        }[role]

        query = (
            f"MATCH (u:User)-[:{rel}]->(submission:Submission) "
            "WHERE u.tag IN $user_tags "
        )
        if submission_tags is not None:
            query += "AND submission.tag IN $submission_tags "
        if ordered:
            query += "ORDER BY submission.created_at DESC "
        query = self._add_limit(query, limit)
        query += "RETURN submission.tag "

        r = self._driver.execute_query(query, user_tags=user_tags, submission_tags = submission_tags, limit = limit, result_transformer_=Result.value)

        return r
    
    def filter_by_quantified_protein(self, protein_tags : List[str], submission_tags : List[str] = None, limit : int = None, ordered : bool = True) -> List[str]:
        ""
        query = (
            "MATCH (p:Protein)<-[:HAS_PROTEINS]-(pg:ProteinGroup) "
            "WHERE p.tag in $protein_tags "
            "MATCH (pg)<-[:QUANTIFIED]-(s:Sample)<-[:HAS_SAMPLE]-(submission:Submission) "
            f"{'WHERE submission.tag in $submission_tags' if submission_tags is not None else ''} " 
            "WITH DISTINCT submission "
            "RETURN submission.tag "
        )
        if ordered:
            query += "ORDER BY submission.created_at DESC "
        query = self._add_limit(query,limit)
        
        r,_,_ = self._driver.execute_query(query, protein_tags = protein_tags, submission_tags = submission_tags, limit = limit)
        return [ri.value() for ri in r] 
        
        
    def filter_by_state(self, states : List[int], submission_tags : List[str] = None, limit : int = None, ordered : bool = True) -> List[str]:
        ""
        query = "MATCH (submission:Submission)-[r:IN_STATE]->(state:State) WHERE r.created_at IS NOT NULL "
        
        if submission_tags is not None:
            query += "AND submission.tag in $submission_tags "  
            
        query += ("WITH submission, r, state "
            "ORDER BY r.created_at DESC "
            "WITH submission, collect({rel: r, state: state.tag}) AS rels "
            #// Get the latest relationship and state per submission
            "WITH submission, rels[0] AS latest "
            #"// Filter submissions whose latest IN_STATE relationship points to the state you want
            "WHERE latest.state IN $states "
            "RETURN submission.tag "
            )
        
        if ordered:
            query += "ORDER BY submission.created_at DESC "
        query = self._add_limit(query,limit)
        r = self._driver.execute_query(query, states = states, submission_tags = submission_tags, limit = limit, result_transformer_=Result.value)
        return r
    
    @staticmethod
    def _tokenize_search_string(search_string: str) -> List[str]:
        """Split a free-text search string into lowercase tokens."""
        return [token.lower() for token in re.split(r"\s+", search_string.strip()) if token]

    def filter_by_search_string(self, search_string : str, submission_tags : List[str] = None, limit : int = None, ordered : bool = True) -> List[str]:
        """Filter submissions by search string in title or tag.

        The search string is split on whitespace into tokens; a submission matches
        only if every token is contained in its title or tag (order-independent, AND semantics).
        """
        tokens = self._tokenize_search_string(search_string)
        if len(tokens) == 0:
            return []

        token_params = {f"token_{index}": token for index, token in enumerate(tokens)}
        token_clauses = " AND ".join(
            f"(toLower(submission.title) CONTAINS ${name} OR toLower(submission.tag) CONTAINS ${name})"
            for name in token_params
        )
        query = (
            "MATCH (submission:Submission) "
            f"{'WHERE submission.tag in $submission_tags AND (' if submission_tags is not None else 'WHERE ('}"
            f"{token_clauses} )"
            "RETURN submission.tag "
        )
        if ordered:
            query += "ORDER BY submission.created_at DESC "
        query = self._add_limit(query,limit)
        
        tags = self._driver.execute_query(query, routing_="r", result_transformer_= Result.value, limit = limit, **token_params)
 
        return tags 
    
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
        """Filter submissions by condition applications (attributes, traits, or search string)."""

        if ca_tags is not None and len(ca_tags) > 0:
            return self._filter_by_ca_tags(ca_tags, submission_tags, include_sample_ca, match_all, limit, ordered)

        if ca_search_string is not None:
            return self._filter_by_ca_search_string(ca_search_string, submission_tags, include_sample_ca, limit, ordered)

        return self._filter_by_attribute_trait(attribute_tag, trait_tags, submission_tags, include_sample_ca, limit, ordered)


    def _filter_by_ca_tags(
        self,
        ca_tags: List[str],
        submission_tags: List[str],
        include_sample_ca: bool,
        match_all: bool,
        limit: int,
        ordered: bool,
    ) -> List[str]:
        """Filter by explicit ca_tags list, with AND/OR logic across tags."""

        where_clauses = []
        if submission_tags is not None:
            where_clauses.append("submission.tag IN $submission_tags")

        if match_all:
            # Every tag in $ca_tags must independently match — parameterized via ALL() to avoid interpolating tags into the query
            per_tag_clauses = [
                "EXISTS { MATCH (submission)-[:HAS_APPLICATION]->(ca:ConditionApplication) WHERE ca.tag = t }"
            ]
            if include_sample_ca:
                per_tag_clauses.append(
                    "EXISTS { MATCH (submission)-[:HAS_SAMPLE]->(sample:Sample)-[:HAS_APPLICATION]->(ca:ConditionApplication) WHERE ca.tag = t }"
                )
            # Tag must appear on submission OR sample (if include_sample_ca), but ALL tags must match
            where_clauses.append(
                "ALL(t IN $ca_tags WHERE (" + " OR ".join(per_tag_clauses) + "))"
            )

        else:
            if include_sample_ca:
                where_clauses.append(
                    "("
                    "EXISTS { MATCH (submission)-[:HAS_APPLICATION]->(ca:ConditionApplication) WHERE ca.tag IN $ca_tags } "
                    "OR EXISTS { MATCH (submission)-[:HAS_SAMPLE]->(sample:Sample)-[:HAS_APPLICATION]->(ca:ConditionApplication) WHERE ca.tag IN $ca_tags }"
                    ")"
                )
                
            else:
                where_clauses.append("ca.tag IN $ca_tags")

        match_clause = (
            "MATCH (submission:Submission)"
            if include_sample_ca or match_all
            else "MATCH (submission:Submission)-[:HAS_APPLICATION]->(ca:ConditionApplication)"
        )

        query = (
            f"{match_clause} "
            f"WHERE {' AND '.join(where_clauses)} "
            "RETURN DISTINCT submission.tag AS submission_tag "
        )
        query = self._maybe_order(query, ordered)
        query = self._add_limit(query, limit)

        return self._driver.execute_query(
            query,
            ca_tags=ca_tags,
            submission_tags=submission_tags,
            limit=limit,
            result_transformer_=Result.value,
        )


    @staticmethod
    def _ca_text_match_clause(token_params: Dict[str, str]) -> str:
        """Cypher text-match clause over the trait/attribute labels of a condition
        application and its whole hierarchy of condition values. Intended for use
        inside an EXISTS { ... } block whose nodes are bound to (ca:ConditionApplication),
        (t:Trait) and (a:Attribute); the same node variables are reused for the value
        level, so the tokens match anywhere down the HAS_VALUE chain."""
        token_clauses = " AND ".join(
            f"(toLower(t.s) CONTAINS ${name} OR toLower(a.s) CONTAINS ${name})"
            for name in token_params
        )
        return (
            f"({token_clauses}) "
            f"OR EXISTS {{ MATCH (ca)-[:HAS_VALUE*1..]->(cv:ConditionValue)-[:INSTANCE_OF]->(t) "
            f"MATCH (cv)-[:OF_ATTRIBUTE]->(a) WHERE {token_clauses} }}"
        )

    def _filter_by_ca_search_string(
        self,
        ca_search_string: str,
        submission_tags: List[str],
        include_sample_ca: bool,
        limit: int,
        ordered: bool,
    ) -> List[str]:
        """Filter by free-text search across trait and attribute labels of a
        submission's condition applications and their nested condition values.

        The search string is split on whitespace into tokens; a submission matches
        only if every token is contained in a trait or attribute label somewhere in
        the condition application hierarchy (order-independent, AND semantics).
        """

        tokens = self._tokenize_search_string(ca_search_string)
        if len(tokens) == 0:
            return []

        token_params = {f"ca_token_{index}": token for index, token in enumerate(tokens)}

        where_clauses = []
        if submission_tags is not None:
            where_clauses.append("submission.tag IN $submission_tags")

        text_match = self._ca_text_match_clause(token_params)

        if include_sample_ca:
            where_clauses.append(
                f"("
                f"EXISTS {{ "
                f"  MATCH (submission)-[:HAS_APPLICATION]->(ca:ConditionApplication)-[:INSTANCE_OF]->(t:Trait) "
                f"  MATCH (ca)-[:OF_ATTRIBUTE]->(a:Attribute) "
                f"  WHERE {text_match} "
                f"}} OR EXISTS {{ "
                f"  MATCH (submission)-[:HAS_SAMPLE]->(sample:Sample)-[:HAS_APPLICATION]->(ca:ConditionApplication)-[:INSTANCE_OF]->(t:Trait) "
                f"  MATCH (ca)-[:OF_ATTRIBUTE]->(a:Attribute) "
                f"  WHERE {text_match} "
                f"}})"
            )
            match_clause = "MATCH (submission:Submission)"
        else:
            where_clauses.append(f"({text_match})")
            match_clause = (
                "MATCH (submission:Submission)-[:HAS_APPLICATION]->(ca:ConditionApplication)-[:INSTANCE_OF]->(t:Trait) "
                "MATCH (ca)-[:OF_ATTRIBUTE]->(a:Attribute)"
            )

        query = (
            f"{match_clause} "
            f"WHERE {' AND '.join(where_clauses)} "
            "RETURN DISTINCT submission.tag AS submission_tag "
        )
        query = self._maybe_order(query, ordered)
        query = self._add_limit(query, limit)

        return self._driver.execute_query(
            query,
            submission_tags=submission_tags,
            limit=limit,
            result_transformer_=Result.value,
            **token_params
        )


    def _filter_by_attribute_trait(
        self,
        attribute_tag: List[str],
        trait_tags: List[str],
        submission_tags: List[str],
        include_sample_ca: bool,
        limit: int,
        ordered: bool,
    ) -> List[str]:
        """Filter by attribute and/or trait tags."""

        def _exists_block(subject: str) -> str:
            """Build an EXISTS { ... } block for a given subject pattern."""
            lines = [
                f"EXISTS {{",
                f"  MATCH ({subject})-[:HAS_APPLICATION]->(ca:ConditionApplication)-[:OF_ATTRIBUTE]->(attr:Attribute)",
            ]
            if attribute_tag is not None:
                lines.append("  WHERE attr.tag IN $attribute_tag")
            if trait_tags is not None:
                lines.append("  MATCH (ca)-[:INSTANCE_OF]->(trait:Trait) WHERE trait.tag IN $trait_tag")
            lines.append("}")
            return " ".join(lines)

        if include_sample_ca:
            where_clauses = []
            if submission_tags is not None:
                where_clauses.append("submission.tag IN $submission_tags")

            where_clauses.append(
                f"({_exists_block('submission')} OR {_exists_block('submission)-[:HAS_SAMPLE]->(sample:Sample')})"
            )

            query = (
                "MATCH (submission:Submission) "
                f"WHERE {' AND '.join(where_clauses)} "
                "RETURN DISTINCT submission.tag AS submission_tag "
            )

        else:
            query = (
                "MATCH (submission:Submission)-[:HAS_APPLICATION]->(ca:ConditionApplication)-[:OF_ATTRIBUTE]->(attr:Attribute) "
            )
            if submission_tags is not None:
                query += "WHERE submission.tag IN $submission_tags "

            if trait_tags is not None:
                query += (
                    "MATCH (ca)-[:INSTANCE_OF]->(trait:Trait) "
                    "WITH submission, COLLECT(DISTINCT attr.tag) AS attr_tags, COLLECT(DISTINCT trait.tag) AS trait_tags "
                )
                conditions = ["ALL(trait_tag IN $trait_tag WHERE trait_tag IN trait_tags)"]
                if attribute_tag is not None:
                    conditions.append("ALL(attr_tag IN $attribute_tag WHERE attr_tag IN attr_tags)")
                query += f"WHERE {' AND '.join(conditions)} "

            elif attribute_tag is not None:
                query += (
                    "WITH submission, COLLECT(DISTINCT attr.tag) AS attr_tags "
                    "WHERE ALL(attr_tag IN $attribute_tag WHERE attr_tag IN attr_tags) "
                )

            query += "RETURN DISTINCT submission.tag AS submission_tag "

        query = self._maybe_order(query, ordered)
        query = self._add_limit(query, limit)

        return self._driver.execute_query(
            query,
            attribute_tag=attribute_tag,
            trait_tags=trait_tags,
            submission_tags=submission_tags,
            limit=limit,
            result_transformer_=Result.value,
        )
        
    def get_published_submission_tags(self) -> List[str]:
        """Returns the tags of all submissions whose latest state is PUBLISHED.
        Published submissions are visible to every user."""
        query = (
            "MATCH (submission:Submission)-[r:IN_STATE]->(s:State {tag: $published_state}) "
            "WHERE NOT EXISTS { (submission)-[r2:IN_STATE]->(:State) WHERE r2.created_at > r.created_at } "
            "RETURN DISTINCT submission.tag AS tag "
        )
        return self._driver.execute_query(query, routing_="r",
                                          published_state=int(SubmissionStatesEnums.PUBLISHED),
                                          result_transformer_=Result.value)

    def _get_users_submission_scope(self, current_user_tag: str) -> List[str]:
        """Get the submission scope for the current user. Cached with a short TTL;
        invalidate_cached_scope / invalidate_all_cached_scopes are called on every
        membership-changing write. The None (curator, unrestricted) case is derived
        from the role on each request and is not cached."""
        cached = get_cached_scope(current_user_tag)
        if cached is not None:
            return cached
        tags = set()
        if not self._users.exists(current_user_tag): raise ValueError(f"User {current_user_tag} does not exist.")
        
        user = self._users.get_user_by_tag(tag = current_user_tag)
        if user.role >= UserRolesEnum.CURATOR:
            return None  # Curators have access to all submissions
        # Published submissions are visible to all users, regardless of role.
        tags.update(self.get_published_submission_tags())
        if user.role == UserRolesEnum.GUEST:
            scope = list(tags)  # Guests only see published submissions
            cache_scope(current_user_tag, scope)
            return scope
        # Group curators are scoped like standard users: only their research
        # groups' submissions plus consortium-shared and own submissions.
        research_groups_tags = self._research_groups.find(user_tags=[current_user_tag])
        for rg_tag in research_groups_tags:
            if not self._research_groups.exists(rg_tag):
                raise ValueError(f"Research group {rg_tag} does not exist.")
            submission_tags = self._research_groups.get_submission_tags(tags = [rg_tag])
            for submission_tag in submission_tags:
                tags.add(submission_tag) 
        ##add submission tags that are shared with a consortium the user is a direct member of
        ##and whose terms were agreed by the head (PI) of one of the users research groups
        if self._consortiums is not None:
            consortium_tags = self._consortiums.find_by_user_with_terms(user_tag = current_user_tag, limit = None)
            for consortium_tag in consortium_tags:
                for submission_tag in self._consortiums.get_submission_tags(tag = consortium_tag):
                    tags.add(submission_tag)       
        ##add submission tags that the user collaborated on and created. /might change the reserach group but remains owner of the submission
        submission_user_tags = self.filter_by_user(user_tags=[current_user_tag], submission_tags=None, limit=None, ordered=True)
        for submission_tag in submission_user_tags:
            tags.add(submission_tag)    
        scope = list(tags)
        cache_scope(current_user_tag, scope)
        return scope
        
    def get_user_submission_scope_tags(self, user_tag : str) -> List[str]:
        """Get the submission scope for a given user."""
        return self._get_users_submission_scope(current_user_tag=user_tag)


    # def has_user_access(self, user_tag : str, submission_tag : str) -> bool:
    #     """Checks if a user has access to a submission. 
    #         This is useful to check if a user can access a submission before returning the submission data. """
    #     user_scope = self._get_users_submission_scope(current_user_tag=user_tag)
    #     if user_scope is None: return True #curator or admin, has access to all submissions
    #     return submission_tag in user_scope
        
    def has_user_access(self, user_tag : str, submission_tag : str) -> bool:
        """Checks if a user has access to a single submission without building the full submission scope.
        This is useful to check if a user can access a submission before returning the submission data.
        """
        if not self._users.exists(user_tag):
            return False

        user = self._users.get_user_by_tag(tag=user_tag)
        if user.role >= UserRolesEnum.CURATOR:
            return True
        query = (
            "MATCH (u:User {tag: $user_tag}), (submission:Submission {tag: $submission_tag}) "
            "RETURN "
            " EXISTS { (u)-[:CREATED|COLLABORATES|VIEWER]->(submission) } "
            "  OR EXISTS { (u)-[:MEMBER_OF]->(:ResearchGroup)<-[:MEMBER_OF]-(:User)-[:CREATED]->(submission) } "
            "  OR EXISTS { MATCH (u)-[:MEMBER_OF]->(c:Consortium)<-[share:SHARED_WITH]-(submission) "
            "              WHERE share.status = 'approved' "
            "              AND EXISTS { MATCH (u)-[:MEMBER_OF]->(:ResearchGroup)-[:CONSORTIUM_TERMS]->(c) } } "
            "  OR EXISTS { MATCH (submission)-[r:IN_STATE]->(s:State {tag: $published_state}) "
            "              WHERE NOT EXISTS { (submission)-[r2:IN_STATE]->(:State) WHERE r2.created_at > r.created_at } } "
            "AS has_access "
        )
        r = self._driver.execute_query(query, routing_="r",
                                    user_tag=user_tag,
                                    submission_tag=submission_tag,
                                    published_state=int(SubmissionStatesEnums.PUBLISHED),
                                    result_transformer_=Result.value)
        return r[0] if len(r) > 0 else False
    
    def find_similar(self, tag : str, current_user_tag : str = None, limit : int = 5, include_sample_ca : bool = False, classify_access : bool = False) -> List[Dict]:
        """Finds the submissions most similar to the given submission.

        Similarity is the Jaccard index over the union of the submission's
        genotype tags and condition application tags. The shared genotypes,
        condition applications and traits are returned so the caller can see
        what actually matched. If current_user_tag is provided, candidates
        are restricted to the user's scope unless classify_access is True, in
        which case every candidate is kept and each result carries an
        'access' classification ('own_group', 'scope' or 'no_access').
        """
        if include_sample_ca:
            target_ca_match = (
                "CALL (t) { "
                "MATCH (t)-[:HAS_APPLICATION]->(tca:ConditionApplication) "
                "RETURN collect(DISTINCT tca.tag) AS stcas } "
                "CALL (t) { "
                "MATCH (t)-[:HAS_SAMPLE]->(:Sample)-[:HAS_APPLICATION]->(stca2:ConditionApplication) "
                "RETURN collect(DISTINCT stca2.tag) AS ssca } "
                "RETURN stcas + [c IN ssca WHERE NOT c IN stcas] AS tags "
            )
        else:
            target_ca_match = (
                "MATCH (t)-[:HAS_APPLICATION]->(tca:ConditionApplication) "
                "RETURN collect(DISTINCT tca.tag) AS tags "
            )
        params = {"tag": tag, "limit": limit}
        access_case = "NULL"
        own_group_match = ""
        own_group_carry = ""
        scope_filter = ""
        if current_user_tag is not None:
            scope_tags = self._get_users_submission_scope(current_user_tag=current_user_tag)
            if scope_tags is not None and len(scope_tags) == 0:
                return []
            if not classify_access:
                if scope_tags is not None:
                    scope_filter = "AND o.tag IN $scope_tags "
                    params["scope_tags"] = scope_tags
            else:
                params["user_tag"] = current_user_tag
                params["scope_tags"] = scope_tags
                own_group_match = (
                    "CALL (o) { "
                    "MATCH (ou:User)-[:CREATED]->(o) "
                    "MATCH (ou)-[:MEMBER_OF]->(rg:ResearchGroup)<-[:MEMBER_OF]-(mu:User {tag : $user_tag}) "
                    "RETURN count(DISTINCT rg) > 0 AS own_group } "
                )
                own_group_carry = "own_group, "
                scope_case = "TRUE" if scope_tags is None else "o.tag IN $scope_tags"
                access_case = (
                    "CASE "
                    "WHEN own_group THEN 'own_group' "
                    f"WHEN {scope_case} THEN 'scope' "
                    "ELSE 'no_access' END"
                )
        ca_import = (
            "CALL (o, tcas) { "
            "MATCH (o)-[:HAS_APPLICATION]->(oca:ConditionApplication) "
            "WHERE oca.tag IN tcas "
            "RETURN collect(DISTINCT oca.tag) AS scas } "
        )
        if include_sample_ca:
            ca_import = (
                "CALL (o, tcas) { "
                "MATCH (o)-[:HAS_APPLICATION]->(oca:ConditionApplication) "
                "WHERE oca.tag IN tcas "
                "RETURN collect(DISTINCT oca.tag) AS scas } "
                "CALL (o, tcas) { "
                "MATCH (o)-[:HAS_SAMPLE]->(:Sample)-[:HAS_APPLICATION]->(soca:ConditionApplication) "
                "WHERE soca.tag IN tcas "
                "RETURN collect(DISTINCT soca.tag) AS sscas } "
                f"WITH t, tgenos, tcas, o, {own_group_carry}ogenos, "
                "scas + [c IN sscas WHERE NOT c IN scas] AS ocas "
            )
        else:
            ca_import += f"WITH t, tgenos, tcas, o, {own_group_carry}ogenos, scas AS ocas "
        query = (
            "MATCH (t:Submission {tag : $tag}) "
            "CALL (t) { "
            "MATCH (t)-[:HAS_SAMPLE]->(:Sample)-[:HAS_GENOTYPE]->(tg:Genotype) "
            "RETURN collect(DISTINCT tg.tag) AS tgenos } "
            f"CALL (t) {{ {target_ca_match}}} "
            "WITH t, tgenos, tags AS tcas "
            "WHERE size(tgenos) + size(tcas) > 0 "
            "MATCH (o:Submission) "
            "WHERE o <> t "
            f"{scope_filter}{own_group_match}"
            "CALL (o) { "
            "MATCH (o)-[:HAS_SAMPLE]->(:Sample)-[:HAS_GENOTYPE]->(og:Genotype) "
            "RETURN collect(DISTINCT og.tag) AS ogenos } "
            f"WITH t, tgenos, tcas, o, {own_group_carry}ogenos "
            f"{ca_import}"
            f"WITH t, tgenos, tcas, o, ogenos, ocas, {own_group_carry}"
            "[g IN tgenos WHERE g IN ogenos] AS shared_genos, "
            "[c IN tcas WHERE c IN ocas] AS shared_cas "
            "WHERE size(shared_genos) + size(shared_cas) > 0 "
            f"WITH t, tgenos, tcas, o, shared_genos, shared_cas, {own_group_carry}"
            "size(ogenos) + size(ocas) AS o_union_size "
            "CALL (o, shared_cas) { "
            "MATCH (o)-[:HAS_APPLICATION]->(sca:ConditionApplication)-[:INSTANCE_OF]->(strait:Trait) "
            "WHERE sca.tag IN shared_cas "
            "RETURN collect(DISTINCT strait.tag) AS traits } "
            f"WITH o.tag AS submission_tag, {access_case} AS access, "
            "toFloat(size(shared_genos) + size(shared_cas)) / "
            "(size(tgenos) + size(tcas) + o_union_size - size(shared_genos) - size(shared_cas)) AS score, "
            "shared_genos AS genotypes, shared_cas AS condition_applications, traits "
            "ORDER BY score DESC, submission_tag ASC "
            "RETURN submission_tag, access, score, genotypes, condition_applications, traits "
            "LIMIT $limit "
        )
        r, _, _ = self._driver.execute_query(query, **params)
        return [
            {
                "submission_tag": ri["submission_tag"],
                **({"access": ri["access"]} if classify_access and current_user_tag is not None else {}),
                "score": ri["score"],
                "genotypes": ri["genotypes"],
                "condition_applications": ri["condition_applications"],
                "traits": ri["traits"],
            }
            for ri in r
        ]

    def _maybe_order(self, query: str, ordered: bool) -> str:
        if ordered:
            query += "ORDER BY submission_tag DESC "
        return query
    
    
    def _build_v2_where(self, scope_tags, search_string, state, trait_tags, attribute_tag,
                        ca_tags, protein_tags, ca_search_string, user_tags, user_role,
                        genotype_tag, consortium_tags, research_group_tags, include_sample_ca, ca_match_all,
                        min_state=None, sample_state=None):
        """Builds the WHERE conditions and query parameters shared by find_v2 and count_v2.
        scope_tags is the requesting users submission scope (None = unrestricted, e.g. curator)."""
        where = []
        params = {}

        # ---- scope (single query equivalent of _get_users_submission_scope) ----
        if scope_tags is not None:
            where.append("submission.tag IN $scope_tags")
            params["scope_tags"] = scope_tags

        # ---- search string: every whitespace-separated token must be contained in title or tag (AND semantics),
        # in the first or last name of the creator, or somewhere in the condition application hierarchy
        # (trait/attribute labels of the CA or any nested condition value) ----
        if search_string is not None:
            tokens = self._tokenize_search_string(search_string)
            if len(tokens) == 0:
                tokens = [""]
            token_params = {f"search_token_{index}": token for index, token in enumerate(tokens)}
            ca_text_match = self._ca_text_match_clause(token_params)
            token_clauses = " AND ".join(
                f"(toLower(submission.title) CONTAINS ${name} OR toLower(submission.tag) CONTAINS ${name})"
                for name in token_params
            )
            ca_exists = (
                "EXISTS { MATCH (submission)-[:HAS_APPLICATION]->(ca:ConditionApplication)-[:INSTANCE_OF]->(t:Trait), "
                "(ca)-[:OF_ATTRIBUTE]->(a:Attribute) WHERE " + ca_text_match + " }"
            )
            user_exists = " AND ".join(
                f"EXISTS {{ MATCH (u:User)-[:CREATED]->(submission) "
                f"WHERE (toLower(u.firstname) CONTAINS ${name} OR toLower(u.lastname) CONTAINS ${name} "
                f"OR toLower(u.firstname + ' ' + u.lastname) CONTAINS ${name}) }}"
                for name in token_params
            )
            where.append(f"((({token_clauses}) OR {ca_exists}) OR ({user_exists}))")
            params.update(token_params)

        # ---- state: latest IN_STATE relationship must point to one of the states / at least min_state ----
        if state is not None or min_state is not None:
            state_conditions = []
            if state is not None:
                state_conditions.append("latest.s IN $states")
                params["states"] = state
            if min_state is not None:
                state_conditions.append("latest.s >= $min_state")
                params["min_state"] = min_state
            where.append(
                "EXISTS { MATCH (submission)-[sr:IN_STATE]->(st:State) "
                "WITH submission, sr, st ORDER BY sr.created_at DESC "
                "WITH submission, collect({c_at: sr.created_at, s: st.tag})[0] AS latest "
                f"WHERE {' AND '.join(state_conditions)} }}"
            )

        # ---- sample processing state: at least one sample of the submission must currently
        # be in the given processing state (its latest IN_PROCESSING_STATE); submissions
        # whose samples never entered the state do not match ----
        if sample_state is not None:
            where.append(
                "EXISTS { MATCH (submission)-[:HAS_SAMPLE]->(sm:Sample) "
                "CALL (sm) { "
                "    OPTIONAL MATCH (sm)-[psr:IN_PROCESSING_STATE]->(pst:SampleProcessingState) "
                "    RETURN pst.tag AS p_tag ORDER BY psr.created_at DESC LIMIT 1 "
                "} "
                "WITH sm, p_tag "
                "WHERE p_tag = $sample_state }"
            )
            params["sample_state"] = sample_state

        # ---- genotype tags: all requested genotypes must be present in the submissions samples ----
        if genotype_tag is not None:
            where.append(
                "ALL(g IN $genotype_tag WHERE EXISTS { MATCH (submission)-[:HAS_SAMPLE]->(:Sample)-[:HAS_GENOTYPE]->(gen:Genotype {tag : g}) })"
            )
            params["genotype_tag"] = genotype_tag

        # ---- condition applications ----
        if ca_tags is not None and len(ca_tags) > 0:
            if ca_match_all:
                per_ca = ["EXISTS { MATCH (submission)-[:HAS_APPLICATION]->(ca:ConditionApplication {tag : t}) }"]
                if include_sample_ca:
                    per_ca.append("EXISTS { MATCH (submission)-[:HAS_SAMPLE]->(:Sample)-[:HAS_APPLICATION]->(ca:ConditionApplication {tag : t}) }")
                where.append(f"ALL(t IN $ca_tags WHERE ({' OR '.join(per_ca)}))")
            else:
                if include_sample_ca:
                    where.append(
                        "(EXISTS { MATCH (submission)-[:HAS_APPLICATION]->(ca:ConditionApplication) WHERE ca.tag IN $ca_tags } "
                        "OR EXISTS { MATCH (submission)-[:HAS_SAMPLE]->(:Sample)-[:HAS_APPLICATION]->(ca:ConditionApplication) WHERE ca.tag IN $ca_tags })"
                    )
                else:
                    where.append(
                        "EXISTS { MATCH (submission)-[:HAS_APPLICATION]->(ca:ConditionApplication) WHERE ca.tag IN $ca_tags }"
                    )
            params["ca_tags"] = ca_tags
        elif ca_search_string is not None:
            ca_tokens = self._tokenize_search_string(ca_search_string)
            if len(ca_tokens) == 0:
                ca_tokens = [""]
            ca_token_params = {f"ca_token_{index}": token for index, token in enumerate(ca_tokens)}
            text_match = self._ca_text_match_clause(ca_token_params)
            submission_ca = (
                "EXISTS { MATCH (submission)-[:HAS_APPLICATION]->(ca:ConditionApplication)-[:INSTANCE_OF]->(t:Trait), "
                "(ca)-[:OF_ATTRIBUTE]->(a:Attribute) WHERE " + text_match + " }"
            )
            if include_sample_ca:
                sample_ca = (
                    "EXISTS { MATCH (submission)-[:HAS_SAMPLE]->(:Sample)-[:HAS_APPLICATION]->(ca:ConditionApplication)-[:INSTANCE_OF]->(t:Trait), "
                    "(ca)-[:OF_ATTRIBUTE]->(a:Attribute) WHERE " + text_match + " }"
                )
                where.append(f"({submission_ca} OR {sample_ca})")
            else:
                where.append(submission_ca)
            params.update(ca_token_params)
        elif attribute_tag is not None or trait_tags is not None:
            def _attr_exists(subject : str) -> str:
                block = (
                    "EXISTS { MATCH (" + subject + ")-[:HAS_APPLICATION]->(ca:ConditionApplication)-[:OF_ATTRIBUTE]->(attr:Attribute)"
                )
                conditions = []
                if attribute_tag is not None:
                    conditions.append("attr.tag IN $attribute_tag")
                if trait_tags is not None:
                    block += " MATCH (ca)-[:INSTANCE_OF]->(trait:Trait)"
                    conditions.append("trait.tag IN $trait_tags")
                if conditions:
                    block += " WHERE " + " AND ".join(conditions)
                block += " }"
                return block

            submission_ca = _attr_exists("submission")
            if include_sample_ca:
                sample_ca = _attr_exists("submission)-[:HAS_SAMPLE]->(:Sample")
                where.append(f"({submission_ca} OR {sample_ca})")
            else:
                where.append(submission_ca)
            if attribute_tag is not None: params["attribute_tag"] = attribute_tag
            if trait_tags is not None: params["trait_tags"] = trait_tags

        # ---- user filter ----
        if user_tags is not None:
            rel = {"creator": "CREATED", "collaborator": "COLLABORATES", "viewer": "VIEWER", "any": "CREATED|COLLABORATES|VIEWER"}[user_role]
            where.append(f"EXISTS {{ MATCH (u:User)-[:{rel}]->(submission) WHERE u.tag IN $user_tags }}")
            params["user_tags"] = user_tags

        # ---- quantified protein ----
        if protein_tags is not None:
            where.append(
                "EXISTS { MATCH (p:Protein)<-[:HAS_PROTEINS]-(pg:ProteinGroup) "
                "WHERE p.tag IN $protein_tags "
                "MATCH (pg)<-[:QUANTIFIED]-(sm:Sample)<-[:HAS_SAMPLE]-(submission) }"
            )
            params["protein_tags"] = protein_tags

        # ---- consortium shares (approved) ----
        if consortium_tags is not None:
            where.append(
                "EXISTS { MATCH (submission)-[sh:SHARED_WITH]->(c:Consortium) "
                "WHERE c.tag IN $consortium_tags AND sh.status = 'approved' }"
            )
            params["consortium_tags"] = consortium_tags

        # ---- research groups: submission created by a member of one of the groups ----
        if research_group_tags is not None:
            where.append(
                "EXISTS { MATCH (rg:ResearchGroup)<-[:MEMBER_OF]-(u:User)-[:CREATED]->(submission) "
                "WHERE rg.tag IN $research_group_tags }"
            )
            params["research_group_tags"] = research_group_tags

        return where, params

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
            ca_match_all : bool = True,
            sample_state : int = None) -> int:
        """Single-query count variant. Counts the submissions matching all given filters
        in ONE Cypher query without materializing the tags (unlike the legacy count that
        runs find() with limit=None and takes len())."""
        scope_tags = self._get_users_submission_scope(current_user_tag=current_user_tag)
        if scope_tags is not None and len(scope_tags) == 0: return 0

        where, params = self._build_v2_where(
            scope_tags = scope_tags,
            search_string = search_string,
            state = state,
            min_state = min_state,
            trait_tags = trait_tags,
            attribute_tag = attribute_tag,
            ca_tags = ca_tags,
            protein_tags = protein_tags,
            ca_search_string = ca_search_string,
            user_tags = user_tags,
            user_role = user_role,
            genotype_tag = genotype_tag,
            consortium_tags = consortium_tags,
            research_group_tags = research_group_tags,
            include_sample_ca = include_sample_ca,
            ca_match_all = ca_match_all,
            sample_state = sample_state,
        )

        query = "MATCH (submission:Submission) "
        if where:
            query += "WHERE " + " AND ".join(where) + " "
        query += "RETURN count(DISTINCT submission.tag) AS n "

        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value, **params)
        return r[0] if len(r) > 0 else 0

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
            user_role : Literal["creator", "collaborator", "any"] = "any",
            genotype_tag : List[str] = None,
            consortium_tags : List[str] = None,
            research_group_tags : List[str] = None,
            include_sample_ca : bool = False,
            ordered : bool = True,
            sort_order : Literal["asc", "desc"] = "desc",
            ca_match_all : bool = True,
            sample_state : int = None,
            limit : int = 10) -> List[str]:
        """Single-query variant of find(). Composes every filter into one Cypher query
        instead of chaining per-filter round trips.
        """
        # ---- user scope: None means unrestricted (curator/admin), [] means no access ----
        scope_tags = self._get_users_submission_scope(current_user_tag=current_user_tag)
        if scope_tags is not None and len(scope_tags) == 0: return []

        where, params = self._build_v2_where(
            scope_tags = scope_tags,
            search_string = search_string,
            state = state,
            min_state = min_state,
            trait_tags = trait_tags,
            attribute_tag = attribute_tag,
            ca_tags = ca_tags,
            protein_tags = protein_tags,
            ca_search_string = ca_search_string,
            user_tags = user_tags,
            user_role = user_role,
            genotype_tag = genotype_tag,
            consortium_tags = consortium_tags,
            research_group_tags = research_group_tags,
            include_sample_ca = include_sample_ca,
            ca_match_all = ca_match_all,
            sample_state = sample_state,
        )

        query = "MATCH (submission:Submission) "
        if where:
            query += "WHERE " + " AND ".join(where) + " "
        query += "WITH DISTINCT submission RETURN submission.tag AS submission_tag "
        if ordered:
            query += f"ORDER BY submission.created_at {sort_order.upper()} "
        query = self._add_limit(query, limit)

        r = self._driver.execute_query(query, routing_="r", limit = limit, result_transformer_=Result.value, **params)
        return r

    def filter_by_consortium(self, consortium_tags : List[str], submission_tags : List[str] = None, limit : int = None, ordered : bool = True) -> List[str]:
        """Returns the submission tags that are shared (approved) with any of the given consortiums."""
        query = (
            "MATCH (c:Consortium) "
            "WHERE c.tag IN $consortium_tags "
            "MATCH (c)<-[r:SHARED_WITH]-(s:Submission) "
            "WHERE r.status = 'approved' "
        )
        if submission_tags is not None:
            query += "AND s.tag IN $submission_tags "
        query += "RETURN s.tag as tag "
        if ordered:
            query += "ORDER BY s.created_at DESC "
        query = self._add_limit(query, limit)
        r = self._driver.execute_query(query, routing_="r",
                                       consortium_tags = consortium_tags,
                                       submission_tags = submission_tags,
                                       limit = limit,
                                       result_transformer_=Result.value)
        return r

    def sort_by_state_duration(self, tags : List[str], limit : int = None) -> List[str]:
        """Sorts the submission tags by how long they have been in their current state, longest first."""
        query = (
            "MATCH (submission:Submission)-[r:IN_STATE]->(:State) "
            "WHERE submission.tag in $tags "
            "WITH submission, max(r.created_at) AS state_since "
            "RETURN submission.tag AS tag, timestamp() - state_since AS duration "
            "ORDER BY duration DESC "
        )
        query = self._add_limit(query,limit)
        r = self._driver.execute_query(query, tags = tags, limit = limit, routing_="r", result_transformer_=Result.data)
        return [ri.get("tag") for ri in r]

    def sort_by_views(self, tags : List[str], limit : int = 10) -> List[str]:
        """Sorts the submission tags by the number of views in descending order."""
        query = (
            "MATCH (submission:Submission)-[:HAS_VIEW_COUNTER]->(vc:ViewCounter) "
            "WHERE submission.tag in $tags "
            "RETURN submission.tag as tag, vc.count as views "
            "ORDER BY vc.views DESC "
        )
        query = self._add_limit(query,limit)
        r = self._driver.execute_query(query, tags = tags, limit = limit, routing_="r", result_transformer_=Result.data)
        return [ri.get("tag") for ri in r]

    def sort_by_samples(self, tags : List[str], limit : int = None) -> List[str]:
        """Sorts the submission tags by their number of non-excluded, non-lost
        samples in descending order (ties broken by newest submission first)."""
        query = (
            "MATCH (submission:Submission) "
            "WHERE submission.tag in $tags "
            "OPTIONAL MATCH (submission)-[:HAS_SAMPLE]->(sample:Sample) "
            "WHERE coalesce(sample.excluded, false) = false AND coalesce(sample.lost, false) = false "
            "WITH submission, count(sample) AS sample_count "
            "RETURN submission.tag AS tag, sample_count "
            "ORDER BY sample_count DESC, submission.created_at DESC "
        )
        query = self._add_limit(query,limit)
        r = self._driver.execute_query(query, tags = tags, limit = limit, routing_="r", result_transformer_=Result.data)
        return [ri.get("tag") for ri in r]
        
    def title_full_text_search(self, query_string : str) -> List[FulltextSearchResult]:
        """Performs a full-text search on submission titles.""" 
        
        r, _ , _ = self._factory.full_text_search("titleSearch",query_string)
        return [ri.data() for ri in r]

        
    def meta_text_search(self, query_string : str) -> List[FulltextSearchResult]:
        ""
        r, _ , _ = self._factory.full_text_search("metatextSearch",query_string)
        return [ri.data() for ri in r]


class Neo4JSubmissionSummary(SubmissionSummaryABC):
    def __init__(self, driver : Driver, meta : MetaABC, attributes : AttributesABC) -> None:
        
        self._driver = driver
        self._meta = meta 
        self._attributes = attributes
        self._factory = Neo4JFactory(driver=driver)
         
         
         
    def get(self, tag: str, sep_string  = "\t") -> List[str]:        
        
        if not self._meta.exists(tag=tag): raise ValueError("The submission tag does not exist.")
        meta = self._meta.get(tags = [tag])
        if len(meta) == 0: raise ValueError("The submission tag does not have meta data.")
        submission_info = meta[0]
        users = self._meta.get_users(tag = tag)
        dataset_attributes = self._meta.get_dataset_attributes(tag = tag)
        _, sample_map = self._meta.get_sample_attributes_and_genotypes(tag=tag, as_sample_map=True)
       
        attributes = self._attributes.get_attributes_and_values_for_submission(submission_tag= tag) #TODO change methid to just return text ?
        attributes.attribute_values
        
        attributes_by_tag = dict([(a.tag, a) for a in attributes.attributes])
        attribute_values_by_tag = dict([(a.tag, a) for a in attributes.attribute_values])
        
        base_strings = [
            submission_info.title, 
            f"Researchers{sep_string}{', '.join([f'{u.firstname} {u.lastname}<{u.email}>' for u in users])}",
            f"Summary created at{sep_string}{datetime.datetime.now()}",
            f"WARNING: Be aware that meta data might be added during the project's life cycle.",
            f"Submission tag{sep_string}{submission_info.tag}",
            f"Samples{sep_string}{submission_info.n_samples}",
        ]
        
        for attribute_tag, attribute_value_tags in dataset_attributes.items():
            if attribute_tag in attributes_by_tag:
                attribute = attributes_by_tag[attribute_tag]
                
                for attribute_value_tag in attribute_value_tags:
                    if attribute_value_tag in attribute_values_by_tag:
                        attribute_value = attribute_values_by_tag[attribute_value_tag]
                        if attribute.has_features_value:
                            base_strings.append(f"{attribute.text}{sep_string}{attribute_value.gene_name}({attribute_value.tag})")
                        else:
                            base_strings.append(f"{attribute.text}{sep_string}{attribute_value.text}")
        base_strings.append(sample_map.to_csv(sep=sep_string))
        return base_strings
