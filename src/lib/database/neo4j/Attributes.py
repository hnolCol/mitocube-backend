from typing import List, Tuple, Literal, Dict
from collections import OrderedDict
from neo4j import Driver, Result
import pandas as pd 
import numpy as np 
from lib.database.abstract.Attributes import AttributesABC

from config.enums.states import SubmissionStatesEnums

from config.models.attributes import AttributeModel, AttributeValueModel, AttributeValuesBySubmissionModel, AttributeUnitResponseModel,  AttributeResponseModel, TraitModel, AttributeTraitTagResponseModel
from config.models.annotations.feature import FeatureModel 
from config.models.feature import FeatureNeoModel
from config.models.attributes import AttributeTreeNode, InsertTraitModel, UpdateTraitModel

from services.json import read_json
from services.regex import build_token_contains_clause, tokenize_search_string


class Neo4JAttributes(AttributesABC):

    def __init__(self, driver : Driver) -> None:
        
        self._driver = driver
        
        
    def _utils_insert_from_file(self, file_path : str = "/Users/PParsa/Documents/GitHub/mitocube-backend/resources/attributes/attributes.json", *args, **kwargs) -> None:
        ""    
                
        
        #DB_SETTINGS = get_db_settings()

        attributes = read_json(file_path)
        
        if "attributes" not in attributes: raise ValueError("The loaded file has to have an 'attributes' key.")
        if "traits" not in attributes: raise ValueError("The loaded file has to have a 'traits' key.")

        attribute_df = pd.DataFrame().from_dict(attributes["attributes"])
        attribute_models = [AttributeModel(**k, s = [k["text"],k["tag"],k["group_tag"]]) for k in attributes["attributes"]]
        
        trait_models = [TraitModel(**k, s = [str(k["text"]),k["description"]]) for k in attributes["traits"]]
        
        min_state_attributes = attribute_df.loc[:,["tag","min_state"]].to_dict(orient="records")
        
        
        children = [{"tag" : a.tag, "children" : a.children} for a in attribute_models if isinstance(a.children,list) and len(a.children) > 0]
        #add attribute groups 

        requirements = [{"tag" : tag, "r" : rs.split("|")} for tag, rs in attribute_df.loc[:,["tag","requires"]].dropna(subset=["requires"]).values]

        unique_attribute_groups = np.unique([attribute_group for attribute_group in attribute_df.loc[:,"attribute_group"].dropna().str.split("|", expand = True).values.flatten() if isinstance(attribute_group,str)])
        attribute_tag_group  = [{'tag' : tag, 'group_tag' : group_tag} for tag, group in attribute_df.loc[:,["tag","attribute_group"]].values if isinstance(group,str) and len(group) > 0 for group_tag in group.split("|")]

        query = (
            "UNWIND $attr_group_tags as ag_tag "
            "MERGE (attribute_group:AttributeGroup {tag : ag_tag}) "
            "ON CREATE "
            "SET attribute_group.created_at = timestamp() "
            #since it is just the tag, there should not be a case where the tag is modified since
            #the tag is unique index
        )
        self._driver.execute_query(query, attr_group_tags = unique_attribute_groups, routing_="w")
        
        #add multilabel attributes 
        query = (
            "UNWIND $single_label_attributes as a "
            "MERGE (attribute:Attribute {tag : a.tag}) "
            "ON CREATE "
            "SET attribute.text = a.text, attribute.priority = a.priority, "
            "attribute.group_tag = a.group_tag, attribute.s = a.s, attribute.created_at = timestamp(), "
            "attribute.allow_input = a.allow_input, attribute.abbr = a.abbr "
            "ON MATCH "
            "SET attribute.text = a.text, attribute.priority = a.priority, "
            "attribute.group_tag = a.group_tag, attribute.s = a.s, attribute.modified_at = timestamp(), "
            "attribute.allow_input = a.allow_input, attribute.abbr = a.abbr "
        )
        
        self._driver.execute_query(query, single_label_attributes = [a.model_dump(exclude_none=True) for a  in attribute_models])
    
        
        
        #add attributes to attributes_group 
        query = (
            "UNWIND $attr_group as attribute_group "
            "MATCH (a:Attribute {tag : attribute_group.tag}) "
            "MATCH (ag:AttributeGroup {tag: attribute_group.group_tag})"
            "MERGE (a)-[:PART_OF]->(ag) "
        )
        
        self._driver.execute_query(query, attr_group = attribute_tag_group)
        
        #add min state for attributes
        query = (
            "UNWIND $state_props as prop "
            "MATCH (a:Attribute {tag : prop.tag}) "
            "MATCH (s:State {tag : prop.min_state}) " 
            "MERGE (a)-[:REQUIRES_STATE]->(s) "
        )
        self._driver.execute_query(query, state_props = min_state_attributes)
        
        
        ## add children/hierarchy to the attributes
        query = (
            "UNWIND $children as h "
            "MATCH (parent:Attribute {tag: h.tag}) "
            "UNWIND h.children as child_tag "
            "MATCH (child:Attribute {tag: child_tag}) "
            "MERGE (parent)-[:IS_CHILD]->(child) "
        )
        self._driver.execute_query(query, children = children, routing_="w")
        
        #add traits 
        query = (
            "UNWIND $traits as trait "
            "MATCH (a:Attribute) WHERE a.tag = trait.attribute_tag "
            "MERGE (t:Trait {tag : trait.tag}) "
            "ON CREATE "
            "SET t.text = trait.text, t.description = trait.description, t.priority = trait.priority, t.created_at = timestamp(), t.s = trait.s "
            "ON MATCH "
            "SET t.text = trait.text, t.description = trait.description, t.priority = trait.priority, t.modified_at = timestamp(), t.s = trait.s "
            "MERGE (a)-[r:HAS_TRAIT]->(t) "
            "RETURN count(r) as count "
        )
        
        r = self._driver.execute_query(query, children = children, routing_="w", traits = [trait.model_dump(exclude_none=True) for trait in trait_models], result_transformer_=Result.value)
        
        print(f"Added {r} traits.")
        
        if requirements is not None and len(requirements) > 0:
            query = (
                "UNWIND $props as prop "
                "MATCH (a:Attribute {tag : prop.tag}) "
                "UNWIND prop.r as req_tag "
                "MATCH (t:Trait {tag : req_tag}) "
                "MERGE (a)-[r:REQUIRES_TRAIT]->(t) "
                "RETURN count(r) as count "
            )
            r = self._driver.execute_query(query, props = requirements, routing_="w", result_transformer_=Result.value)
            print(r,"requirements added.")
        
    def __read_attributes_values_from_tuple_results(self,ri):
            attribute = AttributeModel(**ri[0])
            if attribute.has_features_value:
                values = [FeatureNeoModel(**av) for av in ri[1]]
            else:
                values = [AttributeValueModel(**av) for av in ri[1]]
            return (attribute,values)
        
        
    def allow_input(self, tag : str) -> bool:
        """Checks if the attribute allows for user input."""
        query = (
            "MATCH (a:Attribute {tag : $tag}) RETURN a.allow_input as allow_input "
        )
        r = self._driver.execute_query(query, routing_="r", tag = tag, result_transformer_=Result.value)
        return r[0] if r else False
    
    def attribute(self, tag : str) -> AttributeResponseModel:
        """Returns an attribute by tag."""
        
        if not self.exists(tag=tag):
            raise ValueError(f"Attribute with tag {tag} does not exist.")
           
        
        query = ("MATCH (a:Attribute) WHERE a.tag = $tag RETURN properties(a) ")
        
        r = self._driver.execute_query(query, routing_="r", tag = tag, result_transformer_=Result.value)
        
        props = r[0]
        if props.get("combined"):
            # Synthetic dual-attribute nodes created by the statistics pipeline
            # only carry name/combined; fill the required model fields.
            props.setdefault("text", props.get("name") or tag)
            props.setdefault("allow_input", False)
        return AttributeModel(**props)
    
    
    def find_attribute(self, search_string : str = None, 
                       attribute_groups : str|List[Literal['dataset', 'filter', 'genotype', 'mandatory', 'qc', 'sample', 'user']] = None,
                       min_state : SubmissionStatesEnums = None, 
                       limit : int = 20,
                       group_by : Literal["attribute_group"] = None) -> List[str]|Dict[str, List[str]]:
        if all(a is None for a in [search_string, attribute_groups]): raise ValueError("Either 'search_string', 'attribute_groups' or 'min_state' must be provided.")

        query = "MATCH (a:Attribute) WHERE coalesce(a.combined, false) = false "
            
        token_params = {}
        if search_string is not None:
            search_clause, token_params = build_token_contains_clause("a.s", search_string)
            query += f"AND {search_clause} "
        
        if attribute_groups is not None:

            if isinstance(attribute_groups, str):
                attribute_groups = [attribute_groups]

            query += "AND EXISTS {(ag:AttributeGroup )<-[:PART_OF]-(a) WHERE ag.tag IN $attribute_groups} "
            
            
        if min_state is not None:
            query += "AND EXISTS {(s:State)<-[:REQUIRES_STATE]-(a) WHERE toInteger(s.tag) <= $min_state} "
            
        
        if group_by is not None:
            if group_by == "attribute_group":
                query += "MATCH (groupByNode:AttributeGroup)<-[:PART_OF]-(a) "
            elif group_by == "min_state":
                query += "MATCH (groupByNode:State)<-[:REQUIRES_STATE]-(a) "

            query += "WITH groupByNode.tag as group_by_node, a.tag as tag, a.priority as priority "
            query += "ORDER BY priority DESC, CASE WHEN EXISTS {(a)<-[:IS_CHILD]-(:Attribute)} THEN 1 ELSE 0 END, a.text ASC "
            query += "RETURN group_by_node, collect(tag) as tags "
        else:
            query += "RETURN a.tag ORDER BY a.priority DESC, CASE WHEN EXISTS {(a)<-[:IS_CHILD]-(:Attribute)} THEN 1 ELSE 0 END, a.text ASC "


        if limit is not None:
            query += "LIMIT $limit"
            
        if group_by is not None:
            grouped_attribute_tags = self._driver.execute_query(query_=query,
                        routing_="r",
                        attribute_groups = attribute_groups,
                        result_transformer_=Result.values, #requires this to make the correct grouping
                        min_state = min_state,
                        limit = limit,
                        **token_params)
            
            return OrderedDict(grouped_attribute_tags) 
        
        else:   
            attribute_tags = self._driver.execute_query(
                        query_=query,
                        routing_="r",
                        attribute_groups = attribute_groups,
                        result_transformer_=Result.value,
                        min_state = min_state,
                        limit = limit,
                        **token_params)
        
        
            return attribute_tags 
        
        
    def get_required_traits(self, tag: str) -> List[str]:
        ""
        query = (
            "MATCH (a:Attribute {tag : $tag})-[:REQUIRES_TRAIT]->(t:Trait) "
            "RETURN t.tag as tag ORDER BY t.priority "
        )
        
        r = self._driver.execute_query(query, routing_="r", tag = tag, result_transformer_=Result.value)
        return r

    def get_required_trait_owner_tags(self, required_trait_tags : List[str]) -> Dict[str, List[str]]:
        "Maps each given trait tag to the attribute tags that have this trait via HAS_TRAIT."
        if not required_trait_tags:
            return {}
        query = (
            "UNWIND $required_trait_tags AS trait_tag "
            "OPTIONAL MATCH (a:Attribute)-[:HAS_TRAIT]->(t:Trait {tag : trait_tag}) "
            "RETURN trait_tag, collect(a.tag) as owner_tags "
        )
        r = self._driver.execute_query(query, routing_="r", required_trait_tags=list(required_trait_tags), result_transformer_=Result.values)
        return {trait_tag: owners for trait_tag, owners in r}

    def validate_required_traits_for_parents(self, parents : List[str], required_trait_tags : List[str]) -> List[str]:
        """Returns the required trait tags that are not a trait of any of the given parent
        attributes or of any of their ancestors. A required trait of an attribute must belong
        to one of its parents or to an attribute further up the hierarchy, so that higher-level
        traits can gate the display of nested attributes."""
        if not required_trait_tags:
            return []
        owner_set = set(parents or [])
        for parent_tag in (parents or []):
            owner_set.update(self.get_ancestors(tag=parent_tag))
        owners = self.get_required_trait_owner_tags(required_trait_tags)
        return [t for t in required_trait_tags if not (set(owners.get(t, [])) & owner_set)]

    def get_ancestors(self, tag : str) -> List[str]:
        """Returns all ancestor attribute tags of an attribute, closest parent first.
        If the attribute has no parents, an empty list is returned."""
        query = (
            "MATCH (a:Attribute {tag : $tag}) "
            "MATCH p = (a)<-[:IS_CHILD*1..]-(ancestor:Attribute) "
            "RETURN ancestor.tag as tag, min(length(p)) as distance "
            "ORDER BY distance "
        )
        r = self._driver.execute_query(query, routing_="r", tag = tag, result_transformer_=Result.data)
        return [ri["tag"] for ri in r]

    def get_required_trait_owner_map(self, tag: str) -> Dict[str, List[str]]:
        """Maps each required trait tag of the attribute (REQUIRES_TRAIT) to the attribute tags
        that own the trait. The owner is resolved in Cypher from the unique trait tag via the
        HAS_TRAIT relationship (no string splitting needed)."""
        query = (
            "MATCH (a:Attribute {tag : $tag})-[:REQUIRES_TRAIT]->(t:Trait) "
            "OPTIONAL MATCH (owner:Attribute)-[:HAS_TRAIT]->(t) "
            "RETURN t.tag as trait_tag, collect(owner.tag) as owner_tags "
        )
        r = self._driver.execute_query(query, routing_="r", tag=tag, result_transformer_=Result.values)
        return {ri[0]: ri[1] for ri in r}
        
    def get_abbr(self, tag : str):
        query = (
            "MATCH (a:Attribute {tag : $tag}) RETURN a.abbr as abbr "
        ) 
        r = self._driver.execute_query(query, routing_="r", tag = tag, result_transformer_=Result.value)
        return r[0] if r else None
    
    def count(self) -> int:
        
        query = (
            "MATCH (a:Attribute) "
            "RETURN count(a) "
        )
        
        r = self._driver.execute_query(query_=query, routing_="r", result_transformer_=Result.value)
        return r[0]
    
    def delete(self, tag: str) -> bool:
        query = (
            "MATCH (a:Attribute {tag :$tag})-[:HAS_TRAIT]->t:Trait) "
            "DETACH DELETE a, t "
        )
        self._driver.execute_query(query = query, routing_="w", tag = tag)
                
    def exists(self, tag: str = None, trait: str = None) -> bool:
        if tag is None and trait is None:
            raise ValueError("Either tag or value must be not None and a string")
    
        if tag is not None and trait is None:
            query = (
                "WITH EXISTS {(a:Attribute {tag : $tag})} as exists "
            )
        if tag is not None and trait is not None:
            query = (
                "WITH EXISTS {(a:Attribute {tag :$tag})-[:HAS_TRAIT]-(t:Trait {tag : $trait_tag})} as exists "
                     )
        if trait is not None and tag is None:
            query = (
                "WITH EXISTS {(t:Trait {tag : $trait_tag})} as exists "
                )
        query += "RETURN exists"     
        
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value, tag = tag, trait_tag = trait)
        return r[0]
        
    def find_trait(self, search_string : str, attribute_tag : str = None, limit : int = None) -> List[TraitModel]:
        "" 
        if not isinstance(search_string, str): raise TypeError("search_string must be an instance of a string.")
        
        if search_string == "": return self.get_attribute_values_by_attribute_tag()
        
        query = (
            "MATCH (a:Attribute)-[:HAS_TRAIT]->(t:Trait) "
            "WHERE "
        )
        
        if attribute_tag is not None:
            
            query += "a.tag = $attribute_tag AND "
            
        search_clause, token_params = build_token_contains_clause("t.s", search_string)
        query += (f"{search_clause} "
                  "RETURN t.tag ORDER BY t.priority ")
        
        if limit is not None:
            query += "LIMIT $limit"
        
        trait_tags = self._driver.execute_query(query_=query,
                                       routing_="r",
                                       result_transformer_=Result.value,
                                       attribute_tag = attribute_tag,
                                       limit = limit,
                                       **token_params)
        
        return trait_tags
        
    
    def get(self, 
            tags : List[str] = None,
            attribute_groups : str|List[Literal['dataset', 'filter', 'genotype', 'mandatory', 'qc', 'sample', 'user']] = None,
            attribute_group_operator : Literal["any","all"] = "any",
            min_state : SubmissionStatesEnums = None, 
            limit : int = None,
            group_by : Literal["attribute_group","min_state"] = None) -> List[str]|Dict[str, List[str]]:
        ""
        
        query = (
            "MATCH (a:Attribute) "
            "WHERE coalesce(a.combined, false) = false "
        )
        if tags is not None:
            query += "AND a.tag in $tags "
        
        if attribute_groups is not None:
            if isinstance(attribute_groups,str):
                attribute_groups = [attribute_groups]

            if attribute_group_operator == "all":
                # attributes must be part of every given group
                query += "AND ALL(g IN $attribute_groups WHERE g IN [(a)-[:PART_OF]->(ag:AttributeGroup) | ag.tag]) "
            else:
                query += "AND EXISTS {(ag:AttributeGroup )<-[:PART_OF]-(a) WHERE ag.tag IN $attribute_groups} "
            
        if min_state is not None:
            query += "AND EXISTS {(s:State)<-[:REQUIRES_STATE]-(a) WHERE toInteger(s.tag) <= $min_state} "
            
        if group_by is not None:
            if group_by == "attribute_group":
                query += "MATCH (groupByNode:AttributeGroup)<-[:PART_OF]-(a) "
            elif group_by == "min_state":
                query += "MATCH (groupByNode:State)<-[:REQUIRES_STATE]-(a) "

            query += "WITH groupByNode.tag as group_by_node, a.tag as tag, a.priority as priority "
            query += "ORDER BY priority DESC "
            query += "RETURN group_by_node, collect(tag) as tags "
        else:
            query += "RETURN a.tag ORDER BY a.priority DESC "

        if limit is not None:
            query += "LIMIT $limit"

        if group_by is not None:
            grouped_attribute_tags = self._driver.execute_query(query_=query, 
                                                    routing_="r",
                                                    result_transformer_ = Result.values, 
                                                    tags = tags, 
                                                    attribute_groups = attribute_groups, 
                                                    min_state = min_state,
                                                    limit = limit)

            return OrderedDict(grouped_attribute_tags) 
        else:   
            attribute_tags = self._driver.execute_query(query_=query, 
                                                    routing_="r",
                                                    result_transformer_ = Result.value, 
                                                    tags = tags, 
                                                    attribute_groups = attribute_groups, 
                                                    min_state = min_state,
                                                    limit = limit)
            return attribute_tags


    def values(self, tags : List[str]) -> List[AttributeValueModel|FeatureNeoModel]:
        """
        Returns the value of the given attribute tags. 
        CAUTION: for attributes that allow for features, only the previosuly selected features 
        are returned and not the complete proteome. 

        Parameters
        ----------
        tags : List[str]
            _description_

        Returns
        -------
        List[AttributeValueModel]
            _description_
        """
        query = (
            "MATCH (a:Attribute)-[:HAS_TRAIT]->(av:Trait) "
            "WHERE a.tag in $tags " #WHERE NOT 'Protein' in labels(av) AND 
            "RETURN properties(av)"
        )
        attribute_values = self._driver.execute_query(query_=query,routing_="r",result_transformer_ = Result.value, tags = tags )
        return [FeatureNeoModel(**av) if "gene_name" in av else AttributeValueModel(**av)  for av in attribute_values]
        
        
    def trait(self, trait_tag : str) -> TraitModel:
        
        if self.exists(trait=trait_tag): 
            query = "MATCH (t:Trait {tag : $trait_tag}) RETURN properties(t) "
            r = self._driver.execute_query(query, routing_= "r", result_transformer_= Result.value, trait_tag = trait_tag)
            return TraitModel(**r[0])
        
        raise ValueError("The trait tag is not known.")


    def get_attribute_group_tags(self, limit : int = None) -> List[str]:
        """Returns the attribute group tags."""
        query = (
            "MATCH (ag:AttributeGroup) "
            "RETURN ag.tag "
        )
        if limit is not None:
            query += "LIMIT $limit "
        attribute_group_tags = self._driver.execute_query(query_=query, routing_="r", result_transformer_=Result.value, limit = limit)
        return attribute_group_tags

    def get_children(self, tag : str, limit  : int = None) -> List[str]:
        "Returns the attribute's children tags."
        query = (
            "MATCH (a:Attribute)-[:IS_CHILD]->(child:Attribute) "
            "WHERE a.tag = $tag "
            "RETURN child.tag ORDER by child.priority DESC "
        )
        if limit is not None:
            query += "LIMIT $limit"
            
        attribute_tags = self._driver.execute_query(query_=query, routing_="r", tag = tag, limit = limit, result_transformer_= Result.value)
        if not isinstance(attribute_tags,list): return []
        
        return attribute_tags
    
    def get_groups(self, tag : str) -> List[str]:
        "Returns the attribute's group tags."
        query = (
            "MATCH (a:Attribute)-[:PART_OF]->(ag:AttributeGroup) "
            "WHERE a.tag = $tag "
            "RETURN ag.tag "
        )
        
        attribute_group_tags = self._driver.execute_query(query_=query, routing_="r", tag = tag, result_transformer_= Result.value)
        if not isinstance(attribute_group_tags,list): return []
        
        return attribute_group_tags
    
    def get_trait_tags(self, tag : str = None, limit : int = None) ->  List[str]:
        """Returns the trait_tags for a single attribute tag, if you want to get 
        traits for more than one attribute use '"""
        if tag is not None:
            query = (
                "MATCH (a:Attribute)-[:HAS_TRAIT]->(trait:Trait) "
                "WHERE a.tag = $tag "
            )
        else:
            query = (
                "MATCH (trait:Trait) "
            )
        
        query += "RETURN trait.tag ORDER BY trait.priority DESC "
        if limit is not None:
            query += "LIMIT $limit "
    

        r = self._driver.execute_query(query_=query, routing_="r", result_transformer_=Result.value, tag = tag, limit = limit)
        return r 

        
    def get_trait_text(self, tag : str) -> str:
        "Returns the text associated with a trait tag. If not found, an empty string is returned."

        query = "MATCH (t:Trait {tag : $tag}) RETURN t.text "
        r = self._driver.execute_query(query, routing_="r", tag = tag, result_transformer_=Result.value)
        
        return r[0] if len(r) > 0 else ""
        

    def count_traits(self, tag : str) -> int:
        """Returns the number of traits for a single attribute tag"""
        query = (
            "MATCH (a:Attribute)-[:HAS_TRAIT]->(trait:Trait) "
            "WHERE a.tag = $tag "
        )
        
        query += "RETURN count(trait) "
        
        r = self._driver.execute_query(query_=query, routing_="r", result_transformer_=Result.value, tag = tag)
        return r[0]
    
    def get_values_by_submission_tag(self, submission_tag : str, tags : List[str] = None, include_input : bool = False) -> List[AttributeValueModel]:
        "Returns the props of the attributes and its values."
        
        if tags is not None:
            
            if include_input:
                
                query = (
                    "MATCH (submission:Submission)-[r:HAS_ATTRIBUTE_VALUE]->(av:AttributeValue)"
                    "WHERE submission.tag = $submission_tag AND  av.tag in $tags "
                    "OPTIONAL MATCH (av)-[r_input:HAS_VALUE_OF_UNIT]->(u:Unit)<-[:HAS_UNIT]-(unittype:UnitType) "
                    "WHERE r_input.submission_tag = $submission_tag "
                    "RETURN av.tag as trait_tag, properties(av) as trait, collect({unittype_tag: r_input.unittype_tag, unit_tag : u.tag, value : r_input.value, unit_text: u.text, priority : unittype.priority}) as user_input"
                )
            
            else:
            
                query = (
                    "MATCH (submission:Submission)-[r:HAS_ATTRIBUTE_VALUE]->(av:AttributeValue) "
                    "WHERE submission.tag = $submission_tag AND  av.tag in $tags "
                    "RETURN properties(av) "
                )
            
        
        
        else:
            query = (
                "MATCH (a:Attribute)-[:HAS_TRAIT]->(av:Trait)<-[r:HAS_ATTRIBUTE_VALUE]-(submission:Submission) "
                "WHERE submission.tag = $submission_tag "
                "WITH {attribute_tag : a.tag} as attr_tag, av " #add the attribute tag 
                "RETURN apoc.map.merge(properties(av), attr_tag)"
            )
        
        if include_input:
            r = self._driver.execute_query(query, tags = tags, routing_="r", result_transformer_=Result.data, submission_tag = submission_tag)
            if not isinstance(r,list): raise TypeError("Trait tags did not match any node. Checks the tags or submission_tag")
            return [AttributeValueModel(**ri["trait"], 
                                        user_input=OrderedDict([(user_input["unittype_tag"], {"value" : user_input["value"], "unit_tag" : user_input["unit_tag"], "unit_text" : user_input["unit_text"]}) 
                                                                for user_input in sorted(ri["user_input"], key = lambda x : 0 if x["priority"] is None else -x["priority"])]))
                    for ri in r if "trait" in ri]
        
        attribute_values  = self._driver.execute_query(query, tags = tags, routing_="r", result_transformer_=Result.value, submission_tag = submission_tag)
       # attribute_values_props = [av.value() for av in attribute_values]
        return [AttributeValueModel(**av) for av in attribute_values]
    
    # def get_attributes_and_values_for_submission(self, submission_tag : str) -> AttributeResponseModel:
        
    #     query = (
    #         "MATCH (submission:Submission {tag : $submission_tag}) "
    #         "MATCH (a:Attribute)<-[:HAS_VALUES_FOR_ATTRIBUTE]-(submission)-[:HAS_ATTRIBUTE_VALUE]->(av:AttributeValue) "
    #         "WITH a, av "
    #         "ORDER BY a.priority DESC, a.min_state ASC " 
    #         "WITH {attributes : collect(DISTINCT properties(a)), attribute_values : collect(DISTINCT properties(av))} as output "
    #         "RETURN output"
    #     )
        
    #     r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value, submission_tag=submission_tag)
    
    #     return AttributeResponseModel(**r[0])
    
    
    def get_attribute_values_by_dataset_tags(self, dataset_tags : List[str], attribute_tags : list[str] = None, attribute_value_tags : List[str] = None) -> List[AttributeValuesBySubmissionModel]:
        """Finds all the attribute values that are assigned to the submissions and returns the number of submissions
        that match each attribute value. This is a convenient function to get the submission tags that have 
        an attribute value and how many are used, as used in a filtering approach to indicate the fraction of datasets.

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
                - attribute_value (AttributeValueModel|FeatureModel) : The attribute Value
                - tags (List[str]) : List of submission tags that have the attribute value
                - counts (int) : The number of submission tags, equals len(tags)
        """
        
        
        if attribute_tags is None and attribute_value_tags is None:
            #returns all attribute values for the given dataset tags 
            query = (
                "MATCH (submission:Submission) "
                "WHERE submission.tag in $tags "
                "MATCH (submission)-[:HAS_ATTRIBUTE_VALUE]-(av:AttributeValue) "
                "RETURN properties(av) as attribute_value, collect(submission.tag) as tags, count(submission) as count "
            )
            r, _ , _ = self._driver.execute_query(query, tags=dataset_tags)
            
        elif attribute_tags is None and attribute_value_tags is not None:
            #filtered for set of attribute value tags 
            query = (
                "MATCH (submission:Submission) "
                "WHERE submission.tag in $tags "
                "MATCH (submission)-[:HAS_ATTRIBUTE_VALUE]-(av:AttributeValue) "
                "WHERE av.tag in $attribute_value_tags"
                "RETURN properties(av) as attribute_value, collect(submission.tag) as tags, count(submission) as count "
            )
            r, _ , _ = self._driver.execute_query(query, tags=dataset_tags, attribute_value_tags = attribute_value_tags)
        
        elif attribute_tags is not None and attribute_value_tags is not None:
            #filtered for attribute_tags and attribute_value_tags 
            query = (
                "MATCH (submission:Submission) "
                "WHERE submission.tag in $tags AND EXISTS {(submission)-[:HAS_VALUES_FOR_ATTRIBUTE]->(a:Attribute) WHERE a.tag in $attribute_tags} "
                "MATCH (submission)-[:HAS_ATTRIBUTE_VALUE]-(av:AttributeValue)<-[:HAS_VALUE]-(a:Attribute) "
                "WHERE av.tag in $attribute_value_tags AND a.tag in $attribute_tags "
                "RETURN properties(av) as attribute_value, collect(submission.tag) as tags, count(submission) as count "
            )
            r, _ , _ = self._driver.execute_query(query, tags=dataset_tags, attribute_value_tags = attribute_value_tags, attribute_tags = attribute_tags)
        
        elif attribute_tags is not None and attribute_value_tags is None:
            #filtered for attribute_tags and attribute_value_tags 
            query = (
                "MATCH (submission:Submission) "
                "WHERE submission.tag in $tags AND EXISTS {(submission)-[:HAS_VALUES_FOR_ATTRIBUTE]->(a:Attribute) WHERE a.tag in $attribute_tags} "
                "MATCH (submission)-[:HAS_ATTRIBUTE_VALUE]-(av:AttributeValue)<-[:HAS_VALUE]-(a:Attribute) "
                "WHERE a.tag in $attribute_tags "
                "RETURN properties(av) as attribute_value, collect(submission.tag) as tags, count(submission) as count "
            )
            r, _ , _ = self._driver.execute_query(query, 
                                                  tags=dataset_tags, 
                                                  attribute_tags = attribute_tags,
                                                  database_="neo4j", 
                                            routing_="r")
        return [AttributeValuesBySubmissionModel(**ri.data()) for ri in r]
        
        
    def get_mandatory_attributes(self, state : SubmissionStatesEnums = None) -> List[AttributeModel]:
        
        
        query = (
            "MATCH (a:Attribute) "
            "WHERE a[$mandatory_name] "
        )
        
        if state is not None:
            
            query += "AND EXISTS {(a)-[:REQUIRES_STATE]->(s:State) WHERE s.tag = $state} "
        
        query += "RETURN properties(a) ORDER BY a.priority DESC "
            
        r = self._driver.execute_query(query,routing_="r",result_transformer_=Result.value, state=state, mandatory_name="mandatory_for_active")
        return [AttributeModel(**ri) for ri in r]
    
    
    def get_min_state(self, tag : str) -> str:
        """Returns the minimum state_tag for the given attribute tag."""
        
        query = (
            "MATCH (a:Attribute)-[:REQUIRES_STATE]->(s:State) "
            "WHERE a.tag = $tag "
            "RETURN s.tag  "
        )
        
        r = self._driver.execute_query(query, routing_="r", tag = tag, result_transformer_=Result.value)

        if len(r) == 0:
            raise ValueError(f"Attribute with tag {tag} does not have a minimum state defined.")
        return r[0]

    def get_priority(self, tag : str) -> int:
        """Returns the priority of the attribute with the given tag."""
        
        query = (
            "MATCH (a:Attribute) "
            "WHERE a.tag = $tag "
            "RETURN a.priority "
        )
        
        r = self._driver.execute_query(query, routing_="r", tag = tag, result_transformer_=Result.value)
        
        if len(r) == 0:
            raise ValueError(f"Attribute with tag {tag} does not exist.")
        
        return r[0] 
    
    def get_dataset_attributes(self, min_state : SubmissionStatesEnums = None):
        """Returns attribute that can be used to define a dataset.

        Parameters
        ----------
        min_state : SubmissionStatesEnums, optional
            _description_, by default None

        Returns
        -------
        _type_
            _description_
        """
        if min_state is None:
            return self._get_attributes_by_boolean_param(param_name="allow_for_dataset")
        else:
            return self._get_attributes_by_boolean_param_and_state(param_name="allow_for_dataset", min_state=min_state)
    
    def _get_attributes_by_boolean_param(self, 
                                         param_name : str = "mandatory_for_submission", 
                                         order_param : str = "priority", 
                                         order_direction : Literal["ASC","DESC"] = "DESC",
                                         ) -> List[AttributeModel]:
        ""
        
        query = (
            "MATCH (a:Attribute) "
            "WHERE a[$param_name] "
            "RETURN properties(a) ORDER BY a[$order_param]" + f" {order_direction} "
        )

        r, _, _ = self._driver.execute_query(query,param_name = param_name, order_param = order_param)    
        return [AttributeModel(**ri.value()) for ri in r]
    
    def _get_attributes_by_boolean_param_and_state(self, 
                                         param_name : str = "mandatory_for_submission", 
                                         order_param : str = "priority", 
                                         order_direction : Literal["ASC","DESC"] = "DESC",
                                         min_state : SubmissionStatesEnums = SubmissionStatesEnums.SUBMITTED,
                                         ) -> List[AttributeModel]:
        ""
        
        query = (
            "MATCH (s:State)<-[:REQUIRES_STATE]-(a:Attribute) "
            "WHERE s.tag = $min_state AND a[$param_name] "
            "RETURN properties(a) ORDER BY a[$order_param]" + f" {order_direction} "
        )

        r, _, _ = self._driver.execute_query(query,param_name = param_name, order_param = order_param, min_state = min_state)

        return [AttributeModel(**ri.value()) for ri in r]
        
    
    def get_attribute_values_by_attribute_tag(self, tags :  List[str] = ["att_compound"]) -> List[Tuple[AttributeModel,List[AttributeValueModel]]]:
        """Returns the attribute values for the given attribute_tags 
        

        Parameters
        ----------
        tags : List[str], optional
            _description_, by default ["att_compound"]

        Returns
        -------
        List[Tuple[AttributeModel,List[AttributeValueModel]]]
            _description_
        """
        

        
        query = (
            "MATCH (a:Attribute) "
            "WHERE a.tag in $tags "
            "MATCH (a)-[:HAS_TRAIT]->(av:Trait) "
            "RETURN properties(a) as attribute, collect(properties(av)) as values "
        )
        
        r, _ , _ = self._driver.execute_query(query, 
                                            tags = tags,
                                            database_="neo4j", 
                                            routing_="r")
        return [self.__read_attributes_values_from_tuple_results(ri.values()) for ri in r]
    
    def get_attributes_by_state(self, state : SubmissionStatesEnums = SubmissionStatesEnums.SUBMITTED) -> List[AttributeModel]:
        
        query = (
            "MATCH (s:State)<-[:REQUIRES_STATE]-(a:Attribute) "
            "WHERE s.tag = $state_tag "
            "RETURN properties(a) as attribute "
        )
        
        r, _ , _ = self._driver.execute_query(query, state_tag = state)
        
        return [AttributeModel(**ri[0]) for ri in r]
    
    def get_attributes_for_user(self) -> List[AttributeModel]:
        
        return self._get_attributes_by_boolean_param(param_name="allow_for_user")
    
    def get_attributes(self):
        ""
        
        query = (
            "MATCH (a:Attribute) "
            "MATCH (a)-[:HAS_TRAIT]->(av:Trait) "
            "RETURN properties(a), collect(properties(av)) as values "
        )
        
        return self._driver.execute_query(query)
        
    def get_attributes_by_search_string(self, 
                                        search_string : str, 
                                        min_state : SubmissionStatesEnums = SubmissionStatesEnums.SUBMITTED, 
                                        param_name : str = None, 
                                        limit : int = None):
        """Returns attributes by search query.

        Parameters
        ----------
        search_string : str
            _description_
        min_state : SubmissionStatesEnums, optional
            _description_, by default SubmissionStatesEnums.SUBMITTED
        param_name : str, optional
            _description_, by default None
        """
        query = "MATCH (a:Attribute) "
        
        if min_state is not None:
            query += "WHERE EXISTS {(s:State)<-[:REQUIRES_STATE]-(a) WHERE toInteger(s.tag) <= $min_state} "
        
        if param_name is not None:
            if min_state is None:
                query += "WHERE a[$param_name] "
            else:
                query += "AND a[$param_name] "
        if param_name is None and min_state is None:
            query += "WHERE a.s CONTAINS $search_string "
        else:
            query += "AND a.s CONTAINS $search_string "
        query += (
            "RETURN properties(a) as attribute, [] as traits ORDER BY a.priority DESC "
        )
        
        if limit is not None:
            query += "LIMIT $limit"
        
        r  = self._driver.execute_query(
            query,
            search_string=search_string.lower(),
            min_state = min_state, 
            param_name = param_name, 
            result_transformer_= Result.data,
            limit = limit,
            routing_="r", 
            )
        return r
        
    def find_attributes_and_traits(self, 
                                    search_string : str = None, 
                                    min_state : SubmissionStatesEnums = SubmissionStatesEnums.SUBMITTED, 
                                    limit : int = None, 
                                    attribute_groups : List[Literal['dataset', 'filter', 'genotype', 'mandatory', 'qc', 'sample', 'user'] ]= None,
                                    attribute_tags : List[str] = None,
                                    include_parent_paths : bool = False) -> List[AttributeTraitTagResponseModel]:
        """Finds the attribute and the corresponding attribute values. 
        Please note that if a search matches the attribute, then all attribute value are returned.
        The result is ordered by the attribute priority and trait priority; on equal
        attribute priority, attributes without parents are preferred over child
        attributes so that hierarchy entry points surface first.
        If the search string is None, then all attributes are returned.
        
        Parameters
        ----------
        search_string : str
            _description_
        min_state : SubmissionStatesEnums, optional
            _description_, by default SubmissionStatesEnums.SUBMITTED
        limit : int, optional
            Maximum number of attributes to be returned. Does not account for the traits. 
        Returns
        -------
        List[AttributeTraitTagResponseModel]
            List of attribute_tag and corresponding trait_tags
        """
        query = "MATCH (a:Attribute)-[:HAS_TRAIT]->(t:Trait) "
        
        where_clauses = []
       

        if attribute_tags is not None:
            where_clauses.append("a.tag IN $attribute_tags")
        if min_state is not None:
            where_clauses.append("EXISTS {(a)-[:REQUIRES_STATE]->(s:State) WHERE s.tag <= $min_state}")
        if attribute_groups is not None:
            where_clauses.append("EXISTS {(ag:AttributeGroup)<-[:PART_OF]-(a) WHERE ag.tag IN $attribute_groups}")

        token_params = {}
        if search_string is not None:
            # multi-word searches are matched token-wise with AND semantics, so that
            # e.g. "WT MB" still matches a trait/attribute search string like "MB10 treated WT"
            for index, token in enumerate(tokenize_search_string(search_string)):
                name = f"token_{index}"
                where_clauses.append(f"(a.s CONTAINS ${name} OR t.s CONTAINS ${name})")
                token_params[name] = token

        if where_clauses:
            query += "WHERE " + " AND ".join(where_clauses) + " "

        query += (
            "WITH a, t ORDER BY a.priority DESC, "
            "CASE WHEN EXISTS {(a)<-[:IS_CHILD]-(:Attribute)} THEN 1 ELSE 0 END, "
            "t.priority DESC "
            "RETURN a.tag as attribute_tag, collect(DISTINCT t.tag) as trait_tags "
        )

        if limit is not None:
            query += "LIMIT $limit "
        
        r  = self._driver.execute_query(
            query,
            limit = limit,
            min_state = min_state, 
            attribute_tags = attribute_tags,
            attribute_groups = attribute_groups,
            result_transformer_= Result.data,
            routing_="r", 
            database_="neo4j",
            **token_params)
        
        if not include_parent_paths:
            return [AttributeTraitTagResponseModel(**ri) for ri in r]
        
        parent_chains = self.get_parent_chains([ri["attribute_tag"] for ri in r])
        
        results = []
        for ri in r:
            results.append(AttributeTraitTagResponseModel(
                attribute_tag=ri["attribute_tag"],
                trait_tags=ri["trait_tags"],
                parent_tags=parent_chains.get(ri["attribute_tag"], [])
            ))
        return results

    def _build_relation_clauses(self, children: List[str], parents: List[str], required_trait_tags: List[str]) -> str:
        """Builds the optional UNWIND/MERGE clauses shared by insert() and update()."""
        query = ""
        if children:
            query += (
                "UNWIND $children as child_tag "
                "MATCH (child:Attribute {tag : child_tag}) "
                "MERGE (a)-[:IS_CHILD]->(child) "
                "WITH a "
            )
        if parents:
            query += (
                "UNWIND $parents as parent_tag "
                "MATCH (parent:Attribute {tag : parent_tag}) "
                "MERGE (parent)-[:IS_CHILD]->(a) "
                "WITH a "
            )
        if required_trait_tags:
            query += (
                "UNWIND $required_trait_tags as required_trait_tag "
                "MATCH (t:Trait {tag : required_trait_tag}) "
                "MERGE (a)-[:REQUIRES_TRAIT]->(t) "
            )
        return query


    def _execute_upsert(self, query: str, tag: str, text: str, priority: int, allow_input: bool,
                        abbr: str, group_tags: List[str], children: List[str],
                        parents: List[str], required_trait_tags: List[str],
                        min_state: SubmissionStatesEnums, search_string: str, placeholder: str = None) -> bool:
        """Runs the final insert/update query with the shared parameter set."""
        print(abbr ,"THIS IS THE ABBREVIATION!!")
        ok = self._driver.execute_query(
            query,
            tag=tag, text=text, priority=priority, abbr=abbr,
            group_tags=group_tags, children=children, parents=parents,
            required_trait_tags=required_trait_tags, allow_input=allow_input,
            min_state=min_state, search_string=search_string, placeholder=placeholder,
            routing_="w", result_transformer_=Result.value
        )
        return ok[0] if len(ok) > 0 else False


    def insert(self, tag: str, text: str, priority: int = 500, allow_input: bool = False,
            abbr: str = None, min_state: SubmissionStatesEnums = SubmissionStatesEnums.SUBMITTED,
            group_tags: List[str] = [], parents: List[str] = [], children: List[str] = [],
            required_trait_tags: List[str] = [], placeholder: str = None) -> bool:
        "Insert attributes"
        if self.exists(tag=tag):
            raise ValueError(f"Attribute with tag {tag} already exists.")
        invalid_required = self.validate_required_traits_for_parents(parents, required_trait_tags)
        if invalid_required:
            raise ValueError(f"Required trait tags {invalid_required} are not traits of any of the parent attributes {list(parents)}. A required trait must belong to one of the attribute's parents.")
        search_string = text.lower() + " " + (abbr.lower() if abbr is not None else "") + " " + tag.lower()

        query = (
            "MERGE (a:Attribute {tag : $tag}) "
            "SET a.text = $text, a.priority = $priority, a.allow_input = $allow_input, a.abbr = $abbr, a.placeholder = $placeholder, a.created_at = timestamp(), a.s = $search_string "
            "WITH a "
            "MATCH (s:State {tag : $min_state}) "
            "MERGE (a)-[:REQUIRES_STATE]->(s) "
            "WITH a "
            "UNWIND $group_tags as group_tag "
            "MERGE (ag:AttributeGroup {tag : group_tag}) "
            "ON CREATE SET ag.created_at = timestamp() "
            "MERGE (a)-[:PART_OF]->(ag) "
            "WITH a "
        )
        query += self._build_relation_clauses(children, parents, required_trait_tags)
        query += "RETURN count(a) > 0 "

        return self._execute_upsert(query, tag, text, priority, allow_input, abbr,
                                    group_tags, children, parents, required_trait_tags,
                                    min_state, search_string, placeholder)


    def update(self, tag: str, text: str, priority: int = 500, allow_input: bool = False,
            abbr: str = None, min_state: SubmissionStatesEnums = SubmissionStatesEnums.SUBMITTED,
            group_tags: List[str] = [], parents: List[str] = [], children: List[str] = [],
            required_trait_tags: List[str] = [], placeholder: str = None) -> bool:
        "Update attributes"
        if not self.exists(tag=tag):
            raise ValueError(f"Attribute with tag {tag} does not exist.")
        invalid_required = self.validate_required_traits_for_parents(parents, required_trait_tags)
        print(invalid_required, "INVALID REQUIRED", parents, required_trait_tags)
        if invalid_required:
            raise ValueError(f"Required trait tags {invalid_required} are not traits of any of the parent attributes {list(parents)}. A required trait must belong to one of the attribute's parents.")
        search_string = text.lower() + " " + (abbr.lower() if abbr is not None else "") + " " + tag.lower()

        # delete existing relationships first to avoid duplicates, then reinsert them
        delete_query = (
            "MATCH (a:Attribute {tag : $tag}) "
            "OPTIONAL MATCH (a)-[r:REQUIRES_STATE]->(s:State) "
            "OPTIONAL MATCH (a)-[r1:REQUIRES_TRAIT]->(t:Trait) "
            "OPTIONAL MATCH (a)-[r2:PART_OF]->(ag:AttributeGroup) "
            "OPTIONAL MATCH (a)-[r3:IS_CHILD]->(child:Attribute) "
            "DELETE r, r1, r2, r3 "
        )
        self._driver.execute_query(delete_query, tag=tag, routing_="w", result_transformer_=Result.value)

        query = (
            "MATCH (a:Attribute {tag : $tag}) "
            "SET a.text = $text, a.priority = $priority, a.allow_input = $allow_input, a.abbr = $abbr, a.placeholder = $placeholder, a.modified_at = timestamp(), a.s = $search_string "
            "WITH a "
            "MATCH (s:State {tag : $min_state}) "
            "MERGE (a)-[:REQUIRES_STATE]->(s) "
            "WITH a "
            "UNWIND $group_tags as group_tag "
            "MERGE (ag:AttributeGroup {tag : group_tag}) "
            "ON CREATE SET ag.created_at = timestamp() "
            "MERGE (a)-[:PART_OF]->(ag) "
            "WITH a "
        )
        query += self._build_relation_clauses(children, parents, required_trait_tags)
        query += "RETURN count(a) > 0 "

        return self._execute_upsert(query, tag, text, priority, allow_input, abbr,
                                    group_tags, children, parents, required_trait_tags,
                                    min_state, search_string, placeholder)
        
        
        
    def unit(self, tags : List[str]) -> List[AttributeUnitResponseModel]:
        """Returns the unit by attribute tag

        Parameters
        ----------
        tag : str
            Attribute tag for which the unit should be returned. 

        Returns
        -------
         List[AttributeUnitResponseModel]
            The list of attribute units. Please note that if the attribute 
            tag is not associated with an Attribute it will be simply
            ignored. Therefore the length of the response list 
            might be different from the provided tag's list. 
        """
        
        query = (
            "MATCH (a:Attribute)-[:HAS_UNIT_TYPE]-(ut:UnitType) "
            "WHERE a.tag IN $tags "
            "WITH a, ut "
            "ORDER BY a.priority, ut.priority DESC "
            "RETURN a.tag AS attribute_tag, "
            "       ut.tag AS unit_type_tag, "
            "       ut.text AS unit_type_text "
        )

        
        r = self._driver.execute_query(query, tags = tags, result_transformer_=Result.data)
        return [AttributeUnitResponseModel(**ri) for ri in r ]
    
    
    def get_parents(self, tag : str) -> List[str]:
        """Returns the parent tags for a given attribute tag.

        Parameters
        ----------
        tag : str
            The attribute tag for which the parent tags should be returned.

        Returns
        -------
        List[str]
            A list of parent attribute tags. If the attribute has no parents, an empty list is returned.
        """
        
        query = (
            "MATCH (a:Attribute {tag: $tag})<-[:IS_CHILD]-(parent:Attribute) "
            "RETURN parent.tag ORDER BY parent.priority DESC "
        )
        
        r = self._driver.execute_query(query, routing_="r", tag=tag, result_transformer_=Result.value)
        return r if r else []
    
    def get_parent_chains(self, tags : List[str]) -> Dict[str, List[str]]:
        """Returns the ordered ancestor chain (root first) for each attribute tag.

        Only attributes with a single unambiguous ancestor chain receive a
        non-empty result; ambiguous chains (multiple parents or diamond
        hierarchies) yield an empty list so callers can fall back to a
        chained selection.

        Parameters
        ----------
        tags : List[str]
            The attribute tags for which the ancestor chains should be returned.

        Returns
        -------
        Dict[str, List[str]]
            Maps each attribute tag to its ordered ancestor chain (root first).
        """
        query = (
            "UNWIND $tags AS tag "
            "MATCH (a:Attribute {tag: tag}) "
            "OPTIONAL MATCH path = (a)<-[:IS_CHILD*]-(parent:Attribute) "
            "WITH a, CASE WHEN path IS NULL THEN [a.tag] ELSE [node IN nodes(path) | node.tag] END AS chain "
            "WITH a, collect(DISTINCT chain) AS chains "
            "RETURN a.tag AS attribute_tag, "
            "CASE WHEN size(chains) = 1 THEN reverse(tail(chains[0])) ELSE [] END AS parent_tags "
        )
        r = self._driver.execute_query(query, routing_="r", tags=tags, result_transformer_=Result.data)
        return {ri["attribute_tag"]: ri["parent_tags"] for ri in r}
    
    def get_attribute_hierarchy(self, tags : List[str], submission_tag : str) -> List[AttributeTreeNode]:
        """_summary_

        Parameters
        ----------
        tags : List[str]
            _description_
        
        submission_tag: str 
            The submission tag- 

        Returns
        -------
        List[AttributeTreeNode]
            _description_

        Yields
        ------
        Iterator[List[AttributeTreeNode]]
            AttributeTreeNode that has the following keys:
                - tag : The attribute tag at that level.
                - IS_PARENT_OF: List of tags that are children of the 
                    attribue given by tag.  

        Raises
        ------
        TypeError
            _description_
        """
        
        query = (
            
            #get the attributes that have no hierarchy 
            "UNWIND $tags AS tag "
            "MATCH path = (root:Attribute)-[:IS_PARENT_OF*]->(leaf:Attribute) "
            "WHERE ANY(node IN nodes(path) WHERE node.tag = tag) "
            "  AND EXISTS {(submission:Submission {tag : $submission_tag})-[:HAS_VALUES_FOR_ATTRIBUTE]->(leaf)} "
            "  AND EXISTS {(submission:Submission {tag : $submission_tag})-[:HAS_VALUES_FOR_ATTRIBUTE]->(root)} "
            "WITH collect(path) AS all_paths " #, root_attr, root_tags
            
            "MATCH (root:Attribute) "
            "WHERE root.tag IN $tags AND NOT ANY(path in all_paths WHERE apoc.coll.contains(nodes(path), root)) " #filter out any node that is already in the all_path
            "  AND EXISTS {(submission:Submission {tag : $submission_tag})-[:HAS_VALUES_FOR_ATTRIBUTE]->(root)} "
            "  AND EXISTS {(root)-[:IS_PARENT_OF]->(:Attribute)} "
            "  AND NOT EXISTS {(root)<-[:IS_PARENT_OF]-(:Attribute)} "
            "WITH collect({tag: root.tag, priority: root.priority, min_state: root.min_state, root : true}) AS root_attr, collect(root.tag) as root_tags, all_paths "
            
            #match attributes that are parents but no child is in the tag list. 
            "UNWIND $tags AS tag "
            "MATCH (standalone:Attribute {tag: tag}) "
            "WHERE NOT EXISTS {(standalone)-[:IS_PARENT_OF]-(:Attribute)} "
            "  AND EXISTS {(submission:Submission {tag : $submission_tag})-[:HAS_VALUES_FOR_ATTRIBUTE]->(standalone)} "
            "WITH all_paths, {tag: standalone.tag, priority: standalone.priority, min_state: standalone.min_state, standalone:true} AS no_parent_attr, root_attr, root_tags "
            

            "CALL apoc.convert.toTree(all_paths, false, { "
            "    nodes: {Attribute: ['tag', 'priority', 'min_state']}, "
            "    sortPaths: false "
            "}) YIELD value AS tree "
            "RETURN tree, collect(no_parent_attr) as standalones , root_attr"
        )

        r = self._driver.execute_query(query, routing_="r", tags=tags, submission_tag = submission_tag, result_transformer_=Result.data)
        
        if len(r) == 0: raise TypeError("The response did match a list of length > 0")
        attributes_tree = [ri["tree"] for ri in r if len(ri["tree"]) > 0] + r[0]["standalones"] + r[0]["root_attr"]#standlones are always the same in each item of the array, just take the first one. 
        #maybe bettter to separate the DB queries? 
        attribute_tres_sorted = sorted(attributes_tree, key = lambda x : (-x["min_state"], x["priority"]), reverse=True)
    
        return [AttributeTreeNode(**attributes_tree) for attributes_tree in attribute_tres_sorted]
        





    def _check_pure_trait(self, trait_tag: str) -> None:
        """Raises ValueError if the tag is taken by a dual-label node (e.g. :Modification:Trait).
        Such nodes carry entity specific fields and must be managed through their dedicated endpoints."""
        existing_labels = self._driver.execute_query(
            "MATCH (t {tag: $trait_tag}) RETURN labels(t)",
            routing_="r",
            trait_tag=trait_tag,
            result_transformer_=Result.value,
        )
        if len(existing_labels) > 0 and set(existing_labels[0]) != {"Trait"}:
            raise ValueError(
                f"The tag {trait_tag} is already taken by a node with labels {sorted(existing_labels[0])}. "
                "It must be managed through its dedicated endpoint, not the trait endpoints."
            )

    def insert_trait(self, trait: "InsertTraitModel") -> bool:
        """Inserts a trait for an attribute. Refuses to insert a trait whose tag is already
        taken by a dual-label node (e.g. :Modification:Trait) : such nodes carry entity
        specific fields and must be inserted through their dedicated endpoint instead."""
        self._check_pure_trait(trait.tag)
        query = (
            "MATCH (a:Attribute {tag: $attribute_tag}) "
            "MERGE (t:Trait {tag: $trait_tag}) "
            "ON CREATE "
            "  SET t.text = $text, "
            "      t.description = $description, "
            "      t.value = $value, "
            "      t.priority = $priority, "
            "      t.attribute_tag = $attribute_tag, "
            "      t.s = toLower($text) + ' ' + toLower($description), "
            "      t.created_at = timestamp() "
            "MERGE (a)-[:HAS_TRAIT]->(t) "
            "RETURN t.tag"
        )

        self._driver.execute_query(
            query,
            routing_="w",
            attribute_tag=trait.attribute_tag,
            trait_tag=trait.tag,
            value=trait.value,
            text=trait.text,
            description=trait.description or "",
            priority=trait.priority,
        )
        return True
    

    def update_trait(self, trait_tag: str, trait: UpdateTraitModel) -> bool:
        """Updates a trait's mutable properties (text, description, priority).
        Refuses to update dual-label nodes (e.g. :Modification:Trait)."""
        self._check_pure_trait(trait_tag)
        query = (
            "MATCH (t:Trait {tag: $trait_tag}) "
            "SET t += $props "
            "SET t.s = toLower(coalesce(t.text, '')) + ' ' + toLower(coalesce(t.description, '')), "
            "    t.modified_at = timestamp() "
        )

        self._driver.execute_query(
            query,
            routing_="w",
            trait_tag=trait_tag,
            props=trait.model_dump(exclude_none=True),
        )
        return True
    

    def delete_trait(self, trait_tag: str) -> bool:
        """Deletes a trait if it's not connected to any condition appplication by the relationship [:INSTANCE_OF].
           Raises ValueError if the trait is still in use.
           Refuses to delete dual-label nodes (e.g. :Modification:Trait)."""
        self._check_pure_trait(trait_tag)
        
        
        query = (
            "MATCH (t:Trait {tag: $trait_tag}) "
            "OPTIONAL MATCH (t)<-[:INSTANCE_OF]-(ca:ConditionApplication) "
            "WITH t, count(ca) AS ca_count "
            "FOREACH (_ IN CASE WHEN ca_count = 0 THEN [1] ELSE [] END | "
            "    DETACH DELETE t) "
            "RETURN ca_count"
        )

        r = self._driver.execute_query(
            query,
            routing_="w",
            trait_tag=trait_tag,
            result_transformer_=Result.value,
        )

        if len(r) == 0:
            raise ValueError(f"Trait with tag {trait_tag} does not exist.")

        ca_count = r[0]
        if ca_count > 0:
            raise ValueError(
                f"Trait with tag {trait_tag} cannot be deleted because it is "
                f"still connected to {ca_count} condition application(s)."
            )

        return True


    def export_attributes_and_traits(self) -> dict:
        """Exports all attributes and traits in the seed-file JSON format used by _utils_insert_from_file,
        so it can be fed into a new MitoCube instance."""
        attributes_query = (
            "MATCH (a:Attribute) "
            "OPTIONAL MATCH (a)-[:REQUIRES_STATE]->(s:State) "
            "OPTIONAL MATCH (a)-[:PART_OF]->(ag:AttributeGroup) "
            "OPTIONAL MATCH (a)-[:IS_CHILD]->(child:Attribute) "
            "OPTIONAL MATCH (a)-[:REQUIRES_TRAIT]->(rt:Trait) "
            "WITH a, s, collect(DISTINCT ag.tag) as group_tags, collect(DISTINCT child.tag) as children, "
            "collect(DISTINCT rt.tag) as required_trait_tags "
            "RETURN a.tag as tag, a.text as text, a.priority as priority, a.allow_input as allow_input, "
            "a.abbr as abbr, a.placeholder as placeholder, s.tag as min_state, group_tags, children, required_trait_tags "
            "ORDER BY a.priority DESC "
        )
        attributes = self._driver.execute_query(attributes_query, routing_="r", result_transformer_=Result.data)

        traits_query = (
            "MATCH (a:Attribute)-[:HAS_TRAIT]->(t:Trait) "
            "RETURN a.tag as attribute_tag, t.tag as tag, t.text as text, "
            "t.description as description, t.value as value, t.priority as priority "
            "ORDER BY a.tag, t.priority DESC "
        )
        traits = self._driver.execute_query(traits_query, routing_="r", result_transformer_=Result.data)

        return {"attributes": attributes, "traits": traits}


    def export_traits_by_attribute_tag(self, tag: str) -> List[dict]:
        """Exports all traits (full properties) for a single attribute."""
        if not self.exists(tag=tag):
            raise ValueError(f"Attribute with tag {tag} does not exist.")

        query = (
            "MATCH (a:Attribute {tag: $tag})-[:HAS_TRAIT]->(t:Trait) "
            "RETURN t.tag as tag, t.text as text, t.description as description, "
            "t.value as value, t.priority as priority "
            "ORDER BY t.priority DESC "
        )
        return self._driver.execute_query(query, routing_="r", tag=tag, result_transformer_=Result.data)