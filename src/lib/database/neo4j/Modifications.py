from typing import Dict, List, Optional

from neo4j import Driver, Result

from lib.database.abstract.Modifications import ModificationsABC
from config.enums.states import SubmissionStatesEnums
from config.models.modifications import ModificationInsertModel, ModificationResponseModel, ModificationBaseModel

from services.regex import build_token_contains_clause


class Neo4JModifications(ModificationsABC):
    """Neo4J implementation of the modifications handler. Modifications are stored as
    dual-label (:Modification:Trait) nodes linked to their parent attribute via [:HAS_TRAIT],
    so existing trait queries keep working while UniMod fields live on the node itself."""

    def __init__(self, driver: Driver, attributes=None) -> None:
        self._driver = driver
        self._attributes = attributes

    def seed_defaults_if_missing(self, file_path: str) -> Dict:
        """Seeds the default modifications from the seed file if no modifications exist yet, so
        existing databases are expanded automatically on startup. If the parent attribute does
        not exist it is created, gated by the traits of att_ptm_enrichment (requires), matching
        the attributes seed. Does nothing if any modification is already present, so admin edits
        and deletions are respected."""
        if self.count() > 0:
            return {"seeded": False, "reason": "modifications_already_present"}
        from services.json import read_json
        data = read_json(file_path)
        attribute_tag = data.get("attribute_tag")
        if self._attributes is not None and not self._attributes.exists(tag=attribute_tag):
            gating_trait_tags = self._attributes.get_trait_tags(tag="att_ptm_enrichment") or []
            self._attributes.insert(
                tag=attribute_tag,
                text="Peptide Modification",
                priority=500,
                min_state=SubmissionStatesEnums.PROCESSED,
                group_tags=["filter", "dataset", "sample"],
                parents=["att_ptm_enrichment"] if self._attributes.exists(tag="att_ptm_enrichment") else [],
                required_trait_tags=gating_trait_tags,
            )
        report = self._utils_insert_from_file(file_path)
        return {"seeded": True, "report": report}

    def _utils_insert_from_file(self, file_path: str) -> Dict:
        """Inserts the modifications from a seed file (JSON with the keys 'attribute_tag' and
        'modifications', the entries following ModificationInsertModel). Idempotent: existing
        modifications are merged, admin edits are kept. The parent attribute must exist.
        Returns a report dict with the counts."""
        from services.json import read_json
        from config.models.modifications import ModificationInsertModel

        data = read_json(file_path)
        if "attribute_tag" not in data:
            raise ValueError("The loaded file has to have an 'attribute_tag' key.")
        if "modifications" not in data:
            raise ValueError("The loaded file has to have a 'modifications' key.")
        attribute_tag = data["attribute_tag"]
        inserted = 0
        for entry in data["modifications"]:
            modification = ModificationInsertModel(attribute_tag=attribute_tag, **entry)
            self.insert(modification)
            inserted += 1
        return {"inserted": inserted, "attribute_tag": attribute_tag}

    def _check_unimod_id_unique(self, trait_tag: str, unimod_id: int) -> None:
        """Raises ValueError if another Modification already uses the UniMod id. The UniMod id is the
        join key precursors reference modifications by, so it must be unique among Modification nodes."""
        r = self._driver.execute_query(
            "MATCH (t:Modification:Trait) WHERE t.unimod_id = $unimod_id AND t.tag <> $trait_tag RETURN t.tag LIMIT 1",
            routing_="r",
            unimod_id=unimod_id,
            trait_tag=trait_tag,
            result_transformer_=Result.value,
        )
        if len(r) > 0:
            raise ValueError(f"The UniMod id {unimod_id} is already used by the modification {r[0]}. UniMod ids must be unique.")

    def insert(self, modification: ModificationInsertModel) -> bool:
        """Inserts a modification trait. Raises ValueError if the parent attribute does not exist
        or the UniMod id is already used by another modification."""
        self._check_unimod_id_unique(modification.tag, modification.unimod_id)
        exists = self._driver.execute_query(
            "MATCH (a:Attribute {tag: $attribute_tag}) RETURN a.tag",
            routing_="r",
            attribute_tag=modification.attribute_tag,
            result_transformer_=Result.value,
        )
        if len(exists) == 0:
            raise ValueError(f"The attribute {modification.attribute_tag} does not exist. The modification was not inserted.")

        query = (
            "MATCH (a:Attribute {tag: $attribute_tag}) "
            "MERGE (t:Modification:Trait {tag: $trait_tag}) "
            "ON CREATE "
            "  SET t.text = $text, "
            "      t.description = $description, "
            "      t.value = $value, "
            "      t.priority = $priority, "
            "      t.attribute_tag = $attribute_tag, "
            "      t.unimod_id = $unimod_id, "
            "      t.mass_shift = $mass_shift, "
            "      t.amino_acids = $amino_acids, "
            "      t.hidden = $hidden, "
            "      t.s = $s, "
            "      t.created_at = timestamp() "
            "MERGE (a)-[:HAS_TRAIT]->(t) "
            "RETURN t.tag"
        )

        r = self._driver.execute_query(
            query,
            routing_="w",
            attribute_tag=modification.attribute_tag,
            trait_tag=modification.tag,
            value=modification.value,
            text=modification.text,
            description=modification.description or "",
            priority=modification.priority,
            unimod_id=modification.unimod_id,
            mass_shift=modification.mass_shift,
            amino_acids=modification.amino_acids,
            hidden=modification.hidden,
            s=modification.s,
            result_transformer_=Result.value,
        )
        return len(r) > 0

    def get(self, trait_tag: str) -> Optional[ModificationResponseModel]:
        query = (
            "MATCH (t:Modification:Trait {tag: $trait_tag}) "
            "RETURN t.tag AS tag, t.attribute_tag AS attribute_tag, t.value AS value, t.text AS text, "
            "t.description AS description, t.priority AS priority, t.unimod_id AS unimod_id, "
            "t.mass_shift AS mass_shift, t.amino_acids AS amino_acids, t.hidden AS hidden, t.s AS s"
        )
        r = self._driver.execute_query(query, routing_="r", trait_tag=trait_tag, result_transformer_=Result.data)
        if len(r) == 0:
            return None
        return ModificationResponseModel(**r[0])

    def get_all(self, attribute_tag: Optional[str] = None, include_hidden: bool = True, limit: Optional[int] = None) -> List[ModificationResponseModel]:
        query = (
            "MATCH (t:Modification:Trait) "
            "WHERE ($attribute_tag IS NULL OR t.attribute_tag = $attribute_tag) "
            "  AND ($include_hidden OR coalesce(t.hidden, false) = false) "
            "RETURN t.tag AS tag, t.attribute_tag AS attribute_tag, t.value AS value, t.text AS text, "
            "t.description AS description, t.priority AS priority, t.unimod_id AS unimod_id, "
            "t.mass_shift AS mass_shift, t.amino_acids AS amino_acids, t.hidden AS hidden, t.s AS s "
            "ORDER BY t.priority DESC, t.tag "
        )
        params = {"attribute_tag": attribute_tag, "include_hidden": include_hidden, "limit": limit}
        if limit is not None:
            query += "LIMIT $limit"
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.data, **params)
        return [ModificationResponseModel(**row) for row in r]

    def find(self, search_string: str, attribute_tag: Optional[str] = None, limit: int = 50) -> List[str]:
        """Returns the tags of the modifications whose lowercase search string s matches the tokenized search string."""
        search_clause, token_params = build_token_contains_clause("t.s", search_string)
        query = (
            "MATCH (t:Modification:Trait) "
            f"WHERE {search_clause} "
            "AND ($attribute_tag IS NULL OR t.attribute_tag = $attribute_tag) "
            "RETURN t.tag ORDER BY t.priority DESC LIMIT $limit"
        )
        params = {**token_params, "attribute_tag": attribute_tag, "limit": limit}
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value, **params)
        return r if isinstance(r, list) else []

    def exists(self, trait_tag: str) -> bool:
        query = "MATCH (t:Modification:Trait {tag: $trait_tag}) RETURN count(t) > 0"
        r = self._driver.execute_query(query, routing_="r", trait_tag=trait_tag, result_transformer_=Result.value)
        return bool(r[0])

    def count(self, attribute_tag: Optional[str] = None) -> int:
        query = (
            "MATCH (t:Modification:Trait) "
            "WHERE $attribute_tag IS NULL OR t.attribute_tag = $attribute_tag "
            "RETURN count(t)"
        )
        r = self._driver.execute_query(query, routing_="r", attribute_tag=attribute_tag, result_transformer_=Result.value)
        return int(r[0])

    def update(self, trait_tag: str, modification: ModificationBaseModel) -> bool:
        """Updates a modification's mutable properties and regenerates the lowercase search string.
        Raises ValueError if the modification does not exist or the new UniMod id is already used
        by another modification."""
        self._check_unimod_id_unique(trait_tag, modification.unimod_id)
        query = (
            "MATCH (t:Modification:Trait {tag: $trait_tag}) "
            "SET t += $props, "
            "    t.s = coalesce($s, t.s), "
            "    t.modified_at = timestamp() "
            "RETURN t.tag"
        )
        props = modification.model_dump(exclude_none=True, exclude={"s"})
        r = self._driver.execute_query(
            query,
            routing_="w",
            trait_tag=trait_tag,
            props=props,
            s=modification.s,
            result_transformer_=Result.value,
        )
        if len(r) == 0:
            raise ValueError(f"Modification with tag {trait_tag} does not exist.")
        return True

    def delete(self, trait_tag: str) -> bool:
        """Deletes a modification if it is not referenced by any condition application via [:INSTANCE_OF].
        Raises ValueError if the modification is still in use or does not exist."""
        query = (
            "MATCH (t:Modification:Trait {tag: $trait_tag}) "
            "OPTIONAL MATCH (t)<-[:INSTANCE_OF]-(ca:ConditionApplication) "
            "WITH t, count(ca) AS ca_count "
            "FOREACH (_ IN CASE WHEN ca_count = 0 THEN [1] ELSE [] END | "
            "    DETACH DELETE t) "
            "RETURN ca_count"
        )
        r = self._driver.execute_query(query, routing_="w", trait_tag=trait_tag, result_transformer_=Result.value)
        if len(r) == 0:
            raise ValueError(f"Modification with tag {trait_tag} does not exist.")
        if r[0] > 0:
            raise ValueError(f"Modification with tag {trait_tag} is still referenced by {r[0]} condition application(s) and cannot be deleted.")
        return True
