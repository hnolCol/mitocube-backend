import pytest

from config.models.attributes import InsertTraitModel
from lib.database.neo4j.Attributes import Neo4JAttributes


class FakeDriver:
    """Minimal driver stub returning canned query results in call order."""

    def __init__(self, results):
        self.results = list(results)
        self.queries = []

    def execute_query(self, query, routing_="r", result_transformer_=None, **params):
        self.queries.append(query)
        result = self.results.pop(0)
        return result


def _trait():
    return InsertTraitModel(
        attribute_tag="att_peptide_modification",
        value="phosphorylation",
        text="Phosphorylation",
    )


def test_insert_trait_refuses_dual_label_node():
    driver = FakeDriver(results=[[[ "Modification", "Trait" ]]])
    attributes = Neo4JAttributes(driver=driver)
    with pytest.raises(ValueError, match="Modification"):
        attributes.insert_trait(_trait())
    assert "MERGE" not in driver.queries[0]


def test_insert_trait_allows_pure_trait():
    driver = FakeDriver(results=[[], ["att_peptide_modification:phosphorylation"]])
    attributes = Neo4JAttributes(driver=driver)
    assert attributes.insert_trait(_trait()) is True


def test_update_trait_refuses_dual_label_node():
    driver = FakeDriver(results=[[[ "Modification", "Trait" ]]])
    attributes = Neo4JAttributes(driver=driver)
    with pytest.raises(ValueError, match="Modification"):
        attributes.update_trait("att_peptide_modification:phosphorylation", None)


def test_delete_trait_refuses_dual_label_node():
    driver = FakeDriver(results=[[[ "Modification", "Trait" ]]])
    attributes = Neo4JAttributes(driver=driver)
    with pytest.raises(ValueError, match="Modification"):
        attributes.delete_trait("att_peptide_modification:phosphorylation")
