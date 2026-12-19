from pathlib import Path

from lib.database.neo4j.Modifications import Neo4JModifications

MODIFICATIONS_FILE = Path(__file__).resolve().parents[2] / "resources" / "modifications" / "modifications.json"


class FakeDriver:
    """Routes query results by query content, mimicking neo4j's execute_query."""

    def __init__(self, modification_count=0):
        self.modification_count = modification_count
        self.queries = []

    def execute_query(self, query, routing_="r", result_transformer_=None, **params):
        self.queries.append(query)
        if "RETURN count(t)" in query:
            return [self.modification_count]
        if "unimod_id = $unimod_id" in query:
            return []
        if "MATCH (a:Attribute {tag: $attribute_tag})" in query:
            return ["att_peptide_modification"]
        if "MERGE (t:Modification:Trait" in query:
            return ["att_peptide_modification:inserted"]
        raise AssertionError(f"Unexpected query: {query}")


class FakeAttributes:
    def __init__(self, exists=True, trait_tags=None):
        self.exists_tags = []
        self.inserted = []
        self._exists = exists
        self._trait_tags = trait_tags if trait_tags is not None else ["att_ptm_enrichment:metal"]

    def exists(self, tag=None, trait=None, **kwargs):
        self.exists_tags.append(tag)
        return self._exists if tag == "att_peptide_modification" else True

    def get_trait_tags(self, tag=None, limit=None):
        return self._trait_tags

    def insert(self, **kwargs):
        self.inserted.append(kwargs)
        return True


def test_seed_defaults_when_empty():
    driver = FakeDriver(modification_count=0)
    attributes = FakeAttributes(exists=False)
    modifications = Neo4JModifications(driver=driver, attributes=attributes)

    report = modifications.seed_defaults_if_missing(str(MODIFICATIONS_FILE))

    assert report["seeded"] is True
    assert report["report"]["inserted"] == 10
    assert len(attributes.inserted) == 1
    inserted_attribute = attributes.inserted[0]
    assert inserted_attribute["tag"] == "att_peptide_modification"
    assert inserted_attribute.get("parents", []) == [], "the attribute is seeded ungated; the wiring is left to the admins"
    assert inserted_attribute.get("required_trait_tags", []) == []
    assert len([q for q in driver.queries if "MERGE (t:Modification:Trait" in q]) == 10


def test_seed_defaults_skips_when_modifications_exist():
    driver = FakeDriver(modification_count=3)
    attributes = FakeAttributes()
    modifications = Neo4JModifications(driver=driver, attributes=attributes)

    report = modifications.seed_defaults_if_missing(str(MODIFICATIONS_FILE))

    assert report == {"seeded": False, "reason": "modifications_already_present"}
    assert attributes.inserted == []
    assert len(driver.queries) == 1


def test_seed_defaults_keeps_existing_attribute():
    driver = FakeDriver(modification_count=0)
    attributes = FakeAttributes(exists=True)
    modifications = Neo4JModifications(driver=driver, attributes=attributes)

    report = modifications.seed_defaults_if_missing(str(MODIFICATIONS_FILE))

    assert report["seeded"] is True
    assert attributes.inserted == []
