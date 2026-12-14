import re
from string import ascii_uppercase
from typing import List, Optional, Tuple
from neo4j import Driver, Result

from config.models.plates import PlateInsertModel, PlateModel, PlateOptionModel, PlateOptionsModel, PlateAttributeOptionsModel, PlateRunlistModel, PlateSubmissionModel, PlateSubmissionsLayoutModel, PlateWellSubmissionModel, PlateSubmissionLegendModel
from config.models.attributes import AttributeTree
from lib.database.abstract.Plates import PlatesABC
from lib.database.abstract.ConditionApplications import ConditionApplicationABC
from services.random_generators import get_random_string


# attribute tags of the storage group used for plates
#PLATE_ATTRIBUTES = {"format": "att_container_format", "cold_storage": "att_cold_storage", "container_type": "att_container_type", "vendor": "att_vendor", "plate_color" : "att_container_color"}

# attributes + traits the plates need; created on startup if missing (existing ones are never changed)
STORAGE_GROUP_TAG = "storage"
MANDATORY_GROUP_TAG = "mandatory"
STORAGE_ATTRIBUTES = [
    {"tag": "att_container_format", "text": "Container Format", "mandatory": True, "traits": [
        {"value": "1x8",   "text": "1x8",   "description": "8-tube PCR strip"},
        {"value": "1x12",  "text": "1x12",  "description": "12-tube PCR strip"},
        {"value": "3x5",   "text": "3x5",   "description": "15 wells (PAL)"},
        {"value": "6x9",   "text": "6x9",   "description": "54 wells (PAL)"},
        {"value": "8x12",  "text": "8x12",  "description": "96-well plate"},
        {"value": "16x24", "text": "16x24", "description": "384-well plate"},
    ]},
    {"tag": "att_cold_storage", "text": "Cold Storage", "mandatory": True, "traits": [
        {"value": "-20", "text": "-20 °C freezer", "description": "Standard freezer (-20 °C)"},
        {"value": "-80", "text": "-80 °C freezer", "description": "Ultra-low temperature freezer (-80 °C)"},
    ]},
    {"tag": "att_container_type", "text": "Plate Type", "traits": [
        {"value": "pcr_skirted", "text": "PCR plate (skirted)", "description": "Fully skirted PCR plate, autosampler/robot compatible"},
    ]},
    {"tag": "att_vendor", "text": "Vendor", "traits": [
        {"value": "thermo_fisher", "text": "Thermo Fisher Scientific", "description": "Thermo Fisher Scientific"},
    ]},
    {"tag": "att_container_color", "text": "Plate Color", "traits": [
        {"value": "black", "text": "Black", "description": "Black plate"},
        {"value": "blue", "text": "Blue", "description": "Blue plate"},
        {"value": "green", "text": "Green", "description": "Green plate"},
        {"value": "yellow", "text": "Yellow", "description": "Yellow plate"},
        {"value": "purple", "text": "Purple", "description": "Purple plate"},
        {"value": "red", "text": "Red", "description": "Red plate"},
        {"value": "clear", "text": "Clear", "description": "Clear plate"},
        {"value": "white", "text": "White", "description": "White plate"},
    ]},
]



def _parse_format(value : str) -> Tuple[int, int]:
    "Parses a format trait value like '8x12' into (rows, columns)."
    m = re.fullmatch(r"\s*(\d+)\s*x\s*(\d+)\s*", str(value or ""))
    if m is None:
        raise ValueError(f"Plate format '{value}' is not of the form '<rows>x<columns>' (e.g. 8x12).")
    return int(m.group(1)), int(m.group(2))


class Neo4JPlates(PlatesABC):
    """
    Neo4J implementation of the PlatesABC interface.

    Graph
    -----
    (:User)-[:CREATED]->(:Plate {rows, columns, ...})
    (:Plate)-[:HAS_APPLICATION]->(:ConditionApplication)   # one per selected attribute of the storage group
    (:Run)-[:ON_PLATE {row_index, column_index, position}]->(:Plate)
    (:Run)-[:MEASURES]->(:Sample)
    """

    _PLATE_RETURN = (
        "OPTIONAL MATCH (u:User)-[:CREATED]->(p) "
        "RETURN p{.*, user_tag: u.tag, created_by: u.firstname + ' ' + u.lastname, "
        "   n_used_wells: COUNT {(p)<-[:ON_PLATE]-(:Run)}, "
        "   n_runlists: COUNT { MATCH (p)<-[:ON_PLATE]-(:Run)<-[:HAS_RUN]-(rl:RunList) RETURN DISTINCT rl }, "
        "   n_submissions: COUNT { MATCH (p)<-[:ON_PLATE]-(:Run)<-[:HAS_RUN]-(:RunList)<-[:HAS_RUNLIST]-(s:Submission) RETURN DISTINCT s }, "
        "   format: p.format, "
        "   applications: [(p)-[:HAS_APPLICATION]->(:ConditionApplication)-[:INSTANCE_OF]->(t:Trait)"
        "                   <-[:HAS_TRAIT]-(a:Attribute) "
        "                   | {attribute_tag: a.tag, attribute_text: a.text, trait_tag: t.tag, trait_text: t.text}]"
        "} AS plate "
    )

    def __init__(self, driver : Driver, condition_applications : ConditionApplicationABC):
        self._driver = driver
        self._condition_applications = condition_applications
        self.ensure_storage_attributes()

    def ensure_storage_attributes(self) -> None:
        """Creates the storage attribute group, the plate attributes and their default traits
        if they do not exist yet. Existing attributes and traits are not changed.
        """
        attributes = [
            {
                "tag": a["tag"],
                "text": a["text"],
                "s": f"{a['text'].lower()} {a['tag']}",
                "traits": [
                    {**t,
                     "tag": f"{a['tag']}:{t['value']}",
                     "s": f"{t['text'].lower()} {t['description'].lower()}"}
                    for t in a["traits"]
                ]
            }
            for a in STORAGE_ATTRIBUTES
        ]
        query = (
            "MERGE (ag:AttributeGroup {tag: $group_tag}) "
            "ON CREATE SET ag.created_at = timestamp() "
            "WITH ag "
            "UNWIND $attributes AS attr "
            "MERGE (a:Attribute {tag: attr.tag}) "
            "ON CREATE SET a.text = attr.text, a.priority = 500, a.allow_input = false, "
            "              a.s = attr.s, a.created_at = timestamp() "
            "MERGE (a)-[:PART_OF]->(ag) "
            "WITH a, attr "
            "FOREACH (_ IN CASE WHEN attr.mandatory THEN [1] ELSE [] END | "
            "    MERGE (mg:AttributeGroup {tag: $mandatory_group_tag}) "
            "    ON CREATE SET mg.created_at = timestamp() "
            "    MERGE (a)-[:PART_OF]->(mg)) "
            "WITH a, attr "
            "OPTIONAL MATCH (s:State) WHERE toInteger(s.tag) = 0 "
            "FOREACH (_ IN CASE WHEN s IS NULL THEN [] ELSE [1] END | MERGE (a)-[:REQUIRES_STATE]->(s)) "
            "WITH a, attr "
            "UNWIND attr.traits AS trait "
            "MERGE (t:Trait {tag: trait.tag}) "
            "ON CREATE SET t.text = trait.text, t.description = trait.description, t.value = trait.value, "
            "              t.priority = 500, t.attribute_tag = attr.tag, t.s = trait.s, t.created_at = timestamp() "
            "MERGE (a)-[:HAS_TRAIT]->(t) "
        )
        self._driver.execute_query(query, group_tag=STORAGE_GROUP_TAG, mandatory_group_tag=MANDATORY_GROUP_TAG, attributes=attributes, routing_="w")

    def exists(self, tag : str) -> bool:
        query = (
            "WITH EXISTS {(p:Plate {tag : $tag})} as plate_exists "
            "RETURN plate_exists "
        )
        r = self._driver.execute_query(query, routing_="r", tag=tag, result_transformer_=Result.value)
        return r[0]

    def name_exists(self, name : str) -> bool:
        query = (
            "MATCH (p:Plate) WHERE toLower(p.name) = toLower($name) "
            "RETURN count(p) > 0 "
        )
        r = self._driver.execute_query(query, routing_="r", name=name, result_transformer_=Result.value)
        return r[0] if len(r) > 0 else False

    def next_name(self, rows : int, columns : int) -> str:
        prefix = f"P-{rows * columns}-"
        query = (
            "MATCH (p:Plate) WHERE p.name STARTS WITH $prefix "
            "RETURN p.name "
        )
        names = self._driver.execute_query(query, routing_="r", prefix=prefix, result_transformer_=Result.value)
        pattern = re.compile(rf"^{re.escape(prefix)}(\d+)$")
        numbers = [int(m.group(1)) for name in names if (m := pattern.match(name))]
        return f"{prefix}{(max(numbers) + 1 if numbers else 1):03d}"

    def _get_selected_traits(self, selected : List[Tuple[str, str]]) -> List[dict]:
        """Resolves the selected (attribute_tag, trait_tag) pairs against the storage attribute group.

        Returns
        -------
        List[dict]
            One entry per valid pair with attribute/trait tag, trait text and trait value.

        Raises
        ------
        ValueError
            If a pair does not exist, i.e. the attribute is not part of the storage attribute group
            or the trait does not belong to the attribute.
        """
        query = (
            "UNWIND $selected AS pair "
            "MATCH (a:Attribute {tag : pair.attribute_tag})-[:PART_OF]->(:AttributeGroup {tag : $group_tag}) "
            "MATCH (a)-[:HAS_TRAIT]->(t:Trait {tag : pair.trait_tag}) "
            "RETURN a.tag AS attribute_tag, t.tag AS trait_tag, t.text AS trait_text, t.value AS trait_value "
        )
        r = self._driver.execute_query(query, routing_="r", group_tag=STORAGE_GROUP_TAG,
                                        selected=[{"attribute_tag": a, "trait_tag": t} for a, t in selected],
                                        result_transformer_=Result.data)
        found = {(row["attribute_tag"], row["trait_tag"]) for row in r}
        for attribute_tag, trait_tag in selected:
            if (attribute_tag, trait_tag) not in found:
                raise ValueError(f"Trait '{trait_tag}' does not belong to an attribute of the storage attribute group.")
        return r

    def get_options(self) -> PlateOptionsModel:
        """Returns all attributes of the storage attribute group with their selectable traits.

        The group defines the plates: every attribute added to the group by the admins (also nested
        child attributes like a container material under the container format) is offered in the
        create plate dialog. An attribute whose traits have values of the form '<rows>x<columns>' is
        flagged as the container format. An attribute that is also part of the mandatory attribute
        group is flagged as mandatory.
        """
        query = (
            "MATCH (a:Attribute)-[:PART_OF]->(:AttributeGroup {tag : $group_tag}) "
            "OPTIONAL MATCH (parent:Attribute)-[:IS_CHILD]->(a) "
            "OPTIONAL MATCH (a)-[:PART_OF]->(m:AttributeGroup {tag : $mandatory_group_tag}) "
            "OPTIONAL MATCH (a)-[:HAS_TRAIT]->(t:Trait) "
            "WITH a, parent, m, t ORDER BY t.priority DESC "
            "WITH a, parent, m, collect(t {.tag, .text, .description, .value}) AS traits "
            "RETURN a.tag AS attribute_tag, a.text AS attribute_text, a.description AS attribute_description, "
            "       parent.tag AS parent_tag, m IS NOT NULL AS mandatory, traits "
            "ORDER BY a.priority DESC "
        )
        rows = self._driver.execute_query(query, routing_="r", group_tag=STORAGE_GROUP_TAG,
                                          mandatory_group_tag=MANDATORY_GROUP_TAG, result_transformer_=Result.data)

        attributes = []
        for row in rows:
            traits = []
            for t in row["traits"]:
                if not t.get("tag"):
                    continue
                trait_rows, trait_columns = None, None
                try:
                    trait_rows, trait_columns = _parse_format(t.get("value"))
                except ValueError:
                    pass
                traits.append(PlateOptionModel(tag=t["tag"], text=t["text"], description=t.get("description"),
                                                rows=trait_rows, columns=trait_columns))
            if len(traits) == 0:
                continue
            attributes.append(PlateAttributeOptionsModel(
                tag=row["attribute_tag"],
                text=row["attribute_text"],
                description=row["attribute_description"],
                parent_tag=row["parent_tag"],
                is_format=any(t.rows is not None for t in traits),
                mandatory=row["mandatory"],
                traits=traits,
            ))
        return PlateOptionsModel(attributes=attributes)

    def insert(self, plate : PlateInsertModel, user_tag : str) -> str:
        name = plate.name.strip()

        # validate the selected traits against the storage attribute group
        selected = [(attribute_tag, trait_tag) for attribute_tag, trait_tag in plate.trait_tags.items() if trait_tag]
        if len(selected) == 0:
            raise ValueError("Select the traits of the plate in the storage attribute group.")
        resolved = self._get_selected_traits(selected)

        # attributes that are also part of the mandatory attribute group must have a selected trait;
        # a mandatory child attribute is only enforced when its parent attribute has a selected trait
        options = self.get_options()
        selected_attribute_tags = {attribute_tag for attribute_tag, trait_tag in selected}
        for attribute in options.attributes:
            if not attribute.mandatory:
                continue
            parent = attribute.parent_tag
            while parent:
                if parent not in selected_attribute_tags:
                    break
                parent = next((a.parent_tag for a in options.attributes if a.tag == parent), None)
            else:
                if attribute.tag not in selected_attribute_tags:
                    raise ValueError(f"Select a trait for the mandatory attribute '{attribute.text}'.")

        # the container format is the selected trait with a '<rows>x<columns>' value
        formats = []
        for row in resolved:
            try:
                rows, columns = _parse_format(row["trait_value"])
            except ValueError:
                continue
            formats.append((row, rows, columns))
        if len(formats) != 1:
            raise ValueError("Exactly one selected trait must define the container format (value e.g. 8x12).")
        format_row, rows, columns = formats[0]
        format_text = format_row["trait_text"]

        if self.name_exists(name):
            raise ValueError(f"A plate with the name '{name}' exists already. "
                             f"Suggested name: {self.next_name(rows, columns)}")

        tag = get_random_string(N=10)
        while self.exists(tag):
            tag = get_random_string(N=10)
        query = (
            "MATCH (u:User {tag : $user_tag}) "
            "CREATE (p:Plate {tag : $tag, name : $name, "
            "   format : $format, rows : $rows, columns : $columns, n_wells : $n_wells, "
            "   location : $location, description : $description, created_at : timestamp()}) "
            "MERGE (u)-[:CREATED]->(p) "
            "RETURN p.tag "
        )
        r = self._driver.execute_query(query, routing_="w", result_transformer_=Result.value,
                                       user_tag=user_tag,
                                       tag=tag,
                                       name=name,
                                       format=format_text,
                                       rows=rows,
                                       columns=columns,
                                       n_wells=rows * columns,
                                       location=plate.location,
                                       description=plate.description)
        if len(r) == 0:
            raise ValueError("Plate could not be created (user not found).")

        # create/reuse the condition applications and link them to the plate
        ca_tags = []
        for attribute_tag, trait_tag in selected:
            tree = AttributeTree(tag=attribute_tag, type="attribute", value=None,
                                 children=[AttributeTree(tag=trait_tag, type="trait", value=None, children=[])])
            ca_tags.append(self._condition_applications.insert(condition_application=tree))
        query = (
            "MATCH (p:Plate {tag : $tag}) "
            "UNWIND $ca_tags AS ca_tag "
            "MATCH (ca:ConditionApplication {tag : ca_tag}) "
            "MERGE (p)-[r:HAS_APPLICATION]->(ca) "
            "SET r.created_at = timestamp() "
        )
        self._driver.execute_query(query, routing_="w", tag=tag, ca_tags=ca_tags)
        return tag

 #   def _plate_return_params(self) -> dict:
 #       return {
 #           "format_attribute_tag": PLATE_ATTRIBUTES["format"],
 #          "cold_storage_attribute_tag": PLATE_ATTRIBUTES["cold_storage"],
 #           "plate_type_attribute_tag": PLATE_ATTRIBUTES["container_type"],
 #           "vendor_attribute_tag": PLATE_ATTRIBUTES["vendor"],
 #           "plate_color_attribute_tag": PLATE_ATTRIBUTES["plate_color"]
 #       }

    def get(self, tag : str) -> Optional[PlateModel]:
        query = "MATCH (p:Plate {tag : $tag}) " + self._PLATE_RETURN
        r = self._driver.execute_query(query, routing_="r", tag=tag, result_transformer_=Result.value)
        return PlateModel(**r[0]) if len(r) > 0 else None

    def list(self) -> List[PlateModel]:
        query = "MATCH (p:Plate) " + self._PLATE_RETURN + "ORDER BY plate.created_at DESC "
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value)
        return [PlateModel(**p) for p in r]

    def list_by_submission(self, submission_tag : str) -> List[PlateModel]:
        "Returns all plates on which the submission was measured (via any runlist), newest first."
        query = (
            "MATCH (:Submission {tag : $submission_tag})-[:HAS_RUNLIST]->(:RunList)-[:HAS_RUN]->(:Run)-[:ON_PLATE]->(p:Plate) "
            "WITH DISTINCT p " + self._PLATE_RETURN + "ORDER BY plate.created_at DESC "
        )
        r = self._driver.execute_query(query, routing_="r", submission_tag=submission_tag, result_transformer_=Result.value)
        return [PlateModel(**p) for p in r]

    def search(self, search : Optional[str] = None, user_tag : Optional[str] = None,
               submission_tag : Optional[str] = None, runlist_tag : Optional[str] = None,
               trait_tags : Optional[List[str]] = None,
               created_after : Optional[float] = None, created_before : Optional[float] = None,
               limit : int = 50, offset : int = 0) -> List[PlateModel]:
        """Searches plates by the given filters, newest first. All provided filters are combined
        with AND semantics. The free text *search* is split into whitespace-separated tokens; each
        token must match the plate name, the firstname/lastname of the plate creator, the
        firstname/lastname of the creators of the submissions measured on the plate, the
        tag/label/title of those submissions or the tag of a runlist using the plate."""
        tokens = [token for token in (search or "").split() if token]
        query = (
            "MATCH (p:Plate) "
            "WHERE ($user_tag IS NULL OR EXISTS { MATCH (:User {tag : $user_tag})-[:CREATED]->(p) }) "
            "AND ($submission_tag IS NULL OR EXISTS { MATCH (:Submission {tag : $submission_tag})-[:HAS_RUNLIST]->(:RunList)-[:HAS_RUN]->(:Run)-[:ON_PLATE]->(p) }) "
            "AND ($runlist_tag IS NULL OR EXISTS { MATCH (:RunList {tag : $runlist_tag})-[:HAS_RUN]->(:Run)-[:ON_PLATE]->(p) }) "
            "AND ($created_after IS NULL OR p.created_at >= $created_after) "
            "AND ($created_before IS NULL OR p.created_at <= $created_before) "
            "AND all(t IN $trait_tags WHERE EXISTS { MATCH (p)-[:HAS_APPLICATION]->(:ConditionApplication)-[:INSTANCE_OF]->(:Trait {tag : t}) }) "
            "AND all(tok IN $tokens WHERE "
            "   toLower(p.name) CONTAINS toLower(tok) "
            "   OR EXISTS { MATCH (cu:User)-[:CREATED]->(p) WHERE toLower(cu.firstname) CONTAINS toLower(tok) OR toLower(cu.lastname) CONTAINS toLower(tok) } "
            "   OR EXISTS { MATCH (p)<-[:ON_PLATE]-(:Run)<-[:HAS_RUN]-(rl:RunList) WHERE toLower(rl.tag) CONTAINS toLower(tok) } "
            "   OR EXISTS { MATCH (p)<-[:ON_PLATE]-(:Run)<-[:HAS_RUN]-(:RunList)<-[:HAS_RUNLIST]-(s:Submission) "
            "       WHERE toLower(s.tag) CONTAINS toLower(tok) OR toLower(coalesce(s.label, '')) CONTAINS toLower(tok) OR toLower(coalesce(s.title, '')) CONTAINS toLower(tok) } "
            "   OR EXISTS { MATCH (p)<-[:ON_PLATE]-(:Run)<-[:HAS_RUN]-(:RunList)<-[:HAS_RUNLIST]-(s2:Submission)<-[:CREATED]-(su:User) "
            "       WHERE toLower(su.firstname) CONTAINS toLower(tok) OR toLower(su.lastname) CONTAINS toLower(tok) } "
            ") "
            + self._PLATE_RETURN +
            "ORDER BY plate.created_at DESC SKIP $offset LIMIT $limit "
        )
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value,
                                       tokens=tokens, user_tag=user_tag, submission_tag=submission_tag,
                                       runlist_tag=runlist_tag, trait_tags=list(trait_tags or []),
                                       created_after=created_after, created_before=created_before,
                                       limit=limit, offset=offset)
        return [PlateModel(**p) for p in r]

    def get_search_options(self) -> List[PlateAttributeOptionsModel]:
        """Returns the storage attributes with the traits that are used by at least one plate,
        ordered by attribute text then trait text."""
        query = (
            "MATCH (p:Plate)-[:HAS_APPLICATION]->(:ConditionApplication)-[:INSTANCE_OF]->(t:Trait)<-[:HAS_TRAIT]-(a:Attribute) "
            "RETURN DISTINCT a.tag AS attribute_tag, a.text AS attribute_text, t.tag AS trait_tag, t.text AS trait_text "
            "ORDER BY attribute_text, trait_text "
        )
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.data)
        options : dict = {}
        for row in r:
            attribute = options.setdefault(row["attribute_tag"], {
                "tag": row["attribute_tag"], "text": row["attribute_text"], "traits": []})
            attribute["traits"].append({"tag": row["trait_tag"], "text": row["trait_text"]})
        return [PlateAttributeOptionsModel(**attribute) for attribute in options.values()]

    def get_occupied_positions(self, tag : str) -> List[Tuple[int, int, str]]:
        """The occupied wells of a plate: the wells holding a runlist run and the wells blocked by
        executions of modular procedures (a running execution occupies the wells of both its
        sides; finished executions keep their output wells blocked unless they were released)."""
        query = (
            "MATCH (:Plate {tag : $tag})<-[o:ON_PLATE]-(:Run) "
            "RETURN o.row_index AS row_index, o.column_index AS column_index, o.position AS position "
            "UNION "
            "MATCH (e:ModularProcedureExecution)-[:HAS_WELL]->(w:ExecutionWell) "
            "WHERE (coalesce(e.status, 'RUNNING') = 'RUNNING' OR "
            "coalesce(e.wells_blocked, coalesce(e.status, 'RUNNING') = 'SUCCEEDED')) "
            "AND ((w.side = 'INPUT' AND coalesce(w.plate_tag, e.input_plate_tag) = $tag) OR "
            "(w.side = 'OUTPUT' AND coalesce(w.plate_tag, e.output_plate_tag) = $tag)) "
            "RETURN w.row_index AS row_index, w.column_index AS column_index, w.position AS position "
        )
        r = self._driver.execute_query(query, routing_="r", tag=tag, result_transformer_=Result.data)
        return [(w["row_index"], w["column_index"], w["position"]) for w in r]

    _RUNLISTS_QUERY = (
        "MATCH (p:Plate {tag : $tag})<-[o:ON_PLATE]-(r:Run)<-[:HAS_RUN]-(rl:RunList)<-[:HAS_RUNLIST]-(s:Submission) "
        "OPTIONAL MATCH (u:User)-[:CREATED]->(rl) "
        "RETURN rl.tag AS runlist_tag, rl.created_at AS created_at, "
        "   [(rl)-[:MEASURED_BY]->(i:Trait) | {tag: i.tag, text: i.text}] AS instruments, "
        "   rl.fractionated AS fractionated, rl.scrambled AS scrambled, "
        "   count(r) AS n_runs_on_plate, collect(DISTINCT o.position) AS used_positions, "
        "   u.tag AS user_tag, u.firstname AS user_firstname, u.lastname AS user_lastname, "
        "   s.tag AS submission_tag, coalesce(s.label, s.tag) AS submission_label, s.title AS submission_title "
        "ORDER BY rl.created_at DESC "
    )

    def get_runlists(self, tag : str) -> List[PlateRunlistModel]:
        "Returns all runlists that have at least one run on the plate, newest first."
        r = self._driver.execute_query(self._RUNLISTS_QUERY, routing_="r", tag=tag, result_transformer_=Result.data)
        return [PlateRunlistModel(**row) for row in r]

    _SUBMISSIONS_QUERY = (
        "MATCH (p:Plate {tag : $tag})<-[o:ON_PLATE]-(r:Run)<-[:HAS_RUN]-(rl:RunList)<-[:HAS_RUNLIST]-(s:Submission) "
        "OPTIONAL MATCH (u:User)-[:CREATED]->(s) "
        "WITH s, rl, u, count(r) AS n_runs_on_plate "
        "RETURN s.tag AS submission_tag, coalesce(s.label, s.tag) AS submission_label, "
        "   s.title AS submission_title, "
        "   u.tag AS user_tag, u.firstname AS user_firstname, u.lastname AS user_lastname, "
        "   sum(n_runs_on_plate) AS n_runs_on_plate, count(DISTINCT rl) AS n_runlists "
        "ORDER BY s.tag "
    )

    def get_submissions(self, tag : str) -> List[PlateSubmissionModel]:
        "Returns the distinct submissions that were measured on the plate via any runlist."
        r = self._driver.execute_query(self._SUBMISSIONS_QUERY, routing_="r", tag=tag, result_transformer_=Result.data)
        return [PlateSubmissionModel(**row) for row in r]

    _LAYOUT_QUERY = (
        "MATCH (p:Plate {tag : $tag}) "
        "OPTIONAL MATCH (p)<-[o:ON_PLATE]-(r:Run)<-[:HAS_RUN]-(rl:RunList)<-[:HAS_RUNLIST]-(s:Submission) "
        "OPTIONAL MATCH (u:User)-[:CREATED]->(s) "
        
        "RETURN p.tag AS plate_tag, p.rows AS rows, p.columns AS columns, "
        "   collect(DISTINCT {row_index: o.row_index, column_index: o.column_index, position: o.position, "
        "       submission_tag: s.tag, runlist_tag: rl.tag, run_name: r.text, measured_at: rl.created_at}) AS used, "
        "   collect(DISTINCT {submission_tag: s.tag, submission_label: coalesce(s.label, s.tag), "
        "       submission_title: s.title, user_tag: u.tag, "
        "       user_firstname: u.firstname, user_lastname: u.lastname}) AS submissions "
    )

    def get_submission_layout(self, tag : str) -> Optional[PlateSubmissionsLayoutModel]:
        """Returns the full well grid of the plate with the well -> submission mapping
        and the submission legend. Returns None if the plate does not exist."""
        r = self._driver.execute_query(self._LAYOUT_QUERY, routing_="r", tag=tag, result_transformer_=Result.data)
        if len(r) == 0:
            return None
        row = r[0]
        used = {(w["row_index"], w["column_index"]): w for w in row["used"]
                if w["row_index"] is not None and w["submission_tag"] is not None}
        wells = []
        for row_index in range(row["rows"]):
            for column_index in range(row["columns"]):
                position = f"{ascii_uppercase[row_index]}{column_index + 1}"
                w = used.get((row_index, column_index))
                wells.append(PlateWellSubmissionModel(
                    row_index=row_index, column_index=column_index, position=position,
                    submission_tag=w["submission_tag"] if w else None,
                    runlist_tag=w["runlist_tag"] if w else None,
                    run_name=w["run_name"] if w else None,
                    measured_at=w["measured_at"] if w else None,
                ))
        n_wells = {}
        submissions = []
        for s in row["submissions"]:
            if s["submission_tag"] is None or s["submission_tag"] in n_wells:
                continue
            n_wells[s["submission_tag"]] = sum(1 for w in used.values() if w["submission_tag"] == s["submission_tag"])
            submissions.append(PlateSubmissionLegendModel(**s, n_wells=n_wells[s["submission_tag"]]))
        submissions.sort(key=lambda s : s.submission_tag)
        return PlateSubmissionsLayoutModel(plate_tag=row["plate_tag"], rows=row["rows"], columns=row["columns"],
                                           wells=wells, submissions=submissions)

    def check_positions(self, tag : str, positions : List[List[bool]]) -> None:
        plate = self.get(tag=tag)
        if plate is None:
            raise ValueError(f"Plate {tag} not found.")
        if len(positions) != plate.rows or any(len(row) != plate.columns for row in positions):
            raise ValueError(f"Well selection does not match plate {plate.name} ({plate.rows} x {plate.columns}).")
        taken = [label for r, c, label in self.get_occupied_positions(tag=tag) if positions[r][c]]
        if taken:
            raise ValueError(f"Wells already used on plate {plate.name}: {', '.join(taken)}")

    def delete(self, tag : str) -> bool:
        if len(self.get_occupied_positions(tag=tag)) > 0:
            raise ValueError("Runs are stored on this plate. Delete the runlists first.")
        # only the plate (and its relationships) is removed, condition applications are shared and stay
        self._driver.execute_query("MATCH (p:Plate {tag : $tag}) DETACH DELETE p", routing_="w", tag=tag)
        return True