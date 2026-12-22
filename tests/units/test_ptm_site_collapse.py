import pytest
import pandas as pd

from config.models.ptms import PTMSiteInsertModel, build_multi_site_feature_tag
from lib.database.neo4j.PTMSites import Neo4JPTMSites


class FakeDriver:
    """Returns canned query results in call order (Result.data style list of dicts)."""

    def __init__(self, results):
        self.results = list(results)
        self.queries = []

    def execute_query(self, query, routing_="r", result_transformer_=None, **params):
        self.queries.append(query)
        return self.results.pop(0)


def _make_ptm_sites(single_records, multi_records):
    driver = FakeDriver(results=[single_records, multi_records])
    return Neo4JPTMSites(driver=driver, samples=None), driver


def test_build_multi_site_feature_tag_sorted_positions():
    assert build_multi_site_feature_tag("P12345", [489, 473], "PHOSPHO") == "P12345_473+489_PHOSPHO"


def test_collapse_single_site_sum_and_mean():
    single = [
        {"feature_tag": "P1_S10_PHOSPHO", "protein_group_tag": "pg1", "modification": "PHOSPHO",
         "sample_tag": "s1", "sample_index": 1, "value": 10.0, "precursor_tag": "AAA.2_S5:21"},
        {"feature_tag": "P1_S10_PHOSPHO", "protein_group_tag": "pg1", "modification": "PHOSPHO",
         "sample_tag": "s1", "sample_index": 1, "value": 20.0, "precursor_tag": "BBB.2_S5:21"},
        {"feature_tag": "P1_S10_PHOSPHO", "protein_group_tag": "pg1", "modification": "PHOSPHO",
         "sample_tag": "s2", "sample_index": 2, "value": 6.0, "precursor_tag": "AAA.2_S5:21"},
    ]
    ptm_sites, driver = _make_ptm_sites(single, [])

    frame, metadata = ptm_sites.collapse("sub1", aggregation="sum")
    values = {(row["feature_tag"], row["sample_tag"]): row["value"] for row in frame.to_dict(orient="records")}
    assert values[("P1_S10_PHOSPHO", "s1")] == 30.0
    assert values[("P1_S10_PHOSPHO", "s2")] == 6.0
    site_meta = next(m for m in metadata if m["kind"] == "site")
    assert site_meta["precursor_count"] == 2
    assert site_meta["maps_to"] == ["P1_S10_PHOSPHO"]
    # no entry for s3: missing values are non-existence, no NaN written
    assert ("P1_S10_PHOSPHO", "s3") not in values

    ptm_sites, _ = _make_ptm_sites(single, [])
    frame, _ = ptm_sites.collapse("sub1", aggregation="mean")
    values = {(row["feature_tag"], row["sample_tag"]): row["value"] for row in frame.to_dict(orient="records")}
    assert values[("P1_S10_PHOSPHO", "s1")] == 15.0


def test_collapse_multi_site_feature():
    multi = [
        {"precursor_tag": "CCC.2_S4:21_T8:21", "modification": "phospho",
         "sites": [
             {"tag": "P1_S473_PHOSPHO", "position": 473, "protein_tag": "P1", "protein_group_tag": "pg1", "modification": "PHOSPHO"},
             {"tag": "P1_S489_PHOSPHO", "position": 489, "protein_tag": "P1", "protein_group_tag": "pg1", "modification": "PHOSPHO"},
         ],
         "sample_tag": "s1", "sample_index": 1, "value": 12.0},
    ]
    ptm_sites, driver = _make_ptm_sites([], multi)

    frame, metadata = ptm_sites.collapse("sub1")
    multi_meta = next(m for m in metadata if m["kind"] == "multi_site")
    assert multi_meta["feature_tag"] == "P1_473+489_PHOSPHO"
    assert multi_meta["maps_to"] == ["P1_S473_PHOSPHO", "P1_S489_PHOSPHO"]
    assert multi_meta["precursor_count"] == 1
    assert not any(m["kind"] == "site" for m in metadata), "multi-site precursors must not contribute to single sites"
    assert "MERGE" not in "".join(driver.queries), "collapse must be read-only"


def test_collapse_empty():
    ptm_sites, _ = _make_ptm_sites([], [])
    frame, metadata = ptm_sites.collapse("sub1")
    assert frame.empty and metadata == []


def test_collapse_rejects_unknown_aggregation():
    ptm_sites, _ = _make_ptm_sites([], [])
    with pytest.raises(ValueError, match="sum|mean"):
        ptm_sites.collapse("sub1", aggregation="median")


def test_ptm_site_insert_model_still_valid_without_unimod():
    site = PTMSiteInsertModel(
        protein_group_tag="pg1", protein_tag="P1", position=10,
        modification="PHOSPHO", residue="S", precursor_tags=["AAA.2"],
    )
    assert site.unimod_id is None
    assert site.tag == "P1_10_PHOSPHO"


def test_unmodified_precursor_paths_unaffected():
    """Regression: the PTM site collapse must not interfere with unmodified precursors -
    insert models validate without modifications and quantification rows work unchanged."""
    from config.models.precursors import PrecursorInsertModel
    from config.models.submissions.quantifications import PrecursorQuantificationModel

    precursor = PrecursorInsertModel(tag="PEPTIDEK.2", sequence="PEPTIDEK", charge=2, protein_group_tags=["pg1"])
    assert precursor.modifications == []
    assert precursor.tag == "PEPTIDEK.2"

    quantification = PrecursorQuantificationModel(tag="PEPTIDEK.2", sample_tag="s1", value=22.0)
    assert quantification.modifications == []
    assert quantification.tag == "PEPTIDEK.2"

    ptm_sites, driver = _make_ptm_sites([], [])
    frame, metadata = ptm_sites.collapse("sub1")
    assert frame.empty
    assert metadata == []


def test_collapse_unimod_filter_is_applied_to_both_queries():
    """The unimod_ids filter must reach both collapse queries so a phospho-only
    analysis is not mixed with e.g. methionine oxidation sites."""
    single = [
        {"feature_tag": "P1_S10_PHOSPHO", "protein_group_tag": "pg1", "modification": "PHOSPHO",
         "sample_tag": "s1", "sample_index": 1, "value": 10.0, "precursor_tag": "AAA.2_S5:21"},
    ]
    ptm_sites, driver = _make_ptm_sites(single, [])

    class CapturingDriver(FakeDriver):
        def __init__(self, results):
            super().__init__(results)
            self.params = []

        def execute_query(self, query, routing_="r", result_transformer_=None, **params):
            self.queries.append(query)
            self.params.append(params)
            return self.results.pop(0)

    driver = CapturingDriver(results=[single, []])
    ptm_sites = Neo4JPTMSites(driver=driver, samples=None)
    frame, metadata = ptm_sites.collapse("sub1", unimod_ids=[21])

    assert len(driver.queries) == 2
    for query, params in zip(driver.queries, driver.params):
        assert "m.unimod_id IN $unimod_ids" in query, "the filter clause must be in both queries"
        assert params["unimod_ids"] == [21]

    # without a filter the parameter must be None so all modifications are kept
    driver = CapturingDriver(results=[single, []])
    ptm_sites = Neo4JPTMSites(driver=driver, samples=None)
    ptm_sites.collapse("sub1")
    for query, params in zip(driver.queries, driver.params):
        assert params["unimod_ids"] is None


def test_get_texts_single_multi_and_unknown():
    """The site text resolution for volcano/heatmap labels: single sites, multi-site
    feature tags (via their constituent sites) and unknown tags."""
    from lib.database.neo4j.PTMSites import Neo4JPTMSites

    site_row = {
        "tag": "P1_473_PHOSPHO", "protein_group_tag": "pg1", "position": 473,
        "residue": "S", "modification": "PHOSPHO", "unimod_id": 21, "mod_prefix": "p", "gene_name": "AKT1",
    }

    constituent_rows = [
        site_row,
        {"tag": "P1_489_PHOSPHO", "protein_group_tag": "pg1", "position": 489,
         "residue": "S", "modification": "PHOSPHO", "unimod_id": 21, "mod_prefix": "p", "gene_name": "AKT1"},
    ]

    class TwoPhaseDriver(FakeDriver):
        def __init__(self, results_per_call):
            self.results_per_call = results_per_call
            self.queries = []

        def execute_query(self, query, routing_="r", result_transformer_=None, **params):
            self.queries.append((query, params))
            return self.results_per_call.pop(0)

    driver = TwoPhaseDriver([[site_row], constituent_rows])
    ptm_sites = Neo4JPTMSites(driver=driver, samples=None)

    texts = ptm_sites.get_texts(["P1_473_PHOSPHO", "P1_473+489_PHOSPHO", "not_a_tag"])
    by_tag = {entry["tag"]: entry for entry in texts}

    assert by_tag["P1_473_PHOSPHO"]["kind"] == "site"
    assert by_tag["P1_473_PHOSPHO"]["text"] == "AKT1 pS473"
    assert by_tag["P1_473_PHOSPHO"]["gene_name"] == "AKT1"
    assert by_tag["P1_473_PHOSPHO"]["unimod_id"] == 21

    assert by_tag["P1_473+489_PHOSPHO"]["kind"] == "multi_site"
    assert by_tag["P1_473+489_PHOSPHO"]["text"] == "AKT1 pS473+pS489"
    assert by_tag["P1_473+489_PHOSPHO"]["positions"] == [473, 489]
    assert by_tag["P1_473+489_PHOSPHO"]["unimod_id"] == 21

    assert by_tag["not_a_tag"]["kind"] == "unknown"
    assert by_tag["not_a_tag"]["text"] == "not_a_tag"

    # input order preserved, duplicates removed
    assert [entry["tag"] for entry in texts] == ["P1_473_PHOSPHO", "P1_473+489_PHOSPHO", "not_a_tag"]


def test_get_texts_multi_site_without_known_constituents_falls_back_to_tag_parts():
    from lib.database.neo4j.PTMSites import Neo4JPTMSites

    class TwoPhaseDriver(FakeDriver):
        def __init__(self, results_per_call):
            self.results_per_call = results_per_call
            self.queries = []

        def execute_query(self, query, routing_="r", result_transformer_=None, **params):
            self.queries.append((query, params))
            return self.results_per_call.pop(0)

    driver = TwoPhaseDriver([[], []])
    ptm_sites = Neo4JPTMSites(driver=driver, samples=None)
    texts = ptm_sites.get_texts(["P1_473+489_PHOSPHO"])
    # without a gene name the raw tag is returned - never a protein or protein group tag
    assert texts[0]["text"] == "P1_473+489_PHOSPHO"
    assert texts[0]["kind"] == "multi_site"
    assert texts[0]["gene_name"] is None


def test_get_texts_never_falls_back_to_protein_tags():
    """The display text must use gene names, never protein or protein group tags."""
    from lib.database.neo4j.PTMSites import Neo4JPTMSites

    class TwoPhaseDriver(FakeDriver):
        def __init__(self, results_per_call):
            self.results_per_call = results_per_call
            self.queries = []

        def execute_query(self, query, routing_="r", result_transformer_=None, **params):
            self.queries.append((query, params))
            return self.results_per_call.pop(0)

    no_gene_row = {
        "tag": "P1_473_PHOSPHO", "protein_group_tag": "pg1", "position": 473,
        "residue": "S", "modification": "PHOSPHO", "unimod_id": 21, "mod_prefix": "p", "gene_name": None,
    }
    driver = TwoPhaseDriver([[no_gene_row], []])
    ptm_sites = Neo4JPTMSites(driver=driver, samples=None)
    texts = ptm_sites.get_texts(["P1_473_PHOSPHO"])
    assert texts[0]["text"] == "P1_473_PHOSPHO", "without a gene name the raw tag is returned, not the protein group tag"
    assert texts[0]["gene_name"] is None


def test_get_texts_without_prefix_falls_back_to_full_modification_name():
    from lib.database.neo4j.PTMSites import Neo4JPTMSites

    class TwoPhaseDriver(FakeDriver):
        def __init__(self, results_per_call):
            self.results_per_call = results_per_call
            self.queries = []

        def execute_query(self, query, routing_="r", result_transformer_=None, **params):
            self.queries.append((query, params))
            return self.results_per_call.pop(0)

    row = {
        "tag": "P1_473_PHOSPHO", "protein_group_tag": "pg1", "position": 473,
        "residue": "S", "modification": "PHOSPHO", "unimod_id": 21, "mod_prefix": None, "gene_name": "AKT1",
    }
    driver = TwoPhaseDriver([[row], []])
    ptm_sites = Neo4JPTMSites(driver=driver, samples=None)
    texts = ptm_sites.get_texts(["P1_473_PHOSPHO"])
    assert texts[0]["text"] == "AKT1 S473 PHOSPHO"


def test_collapse_multiplicity_is_counted_per_modification():
    """Regression lock on the query shape: a precursor with ox + phospho (one edge per
    modification) counts as unique evidence for each of its single sites, while a precursor
    with the same modification at two positions does not - the single-site query requires
    exactly one CARRIES edge to the site's Modification node, and the multi-site query
    counts carries per modification before forming a feature."""
    class CapturingDriver(FakeDriver):
        def __init__(self, results):
            super().__init__(results)

    driver = CapturingDriver(results=[[], []])
    ptm_sites = Neo4JPTMSites(driver=driver, samples=None)
    ptm_sites.collapse("sub1")
    single_site_query, multi_site_query = driver.queries[0], driver.queries[1]
    assert "count { (pre)-[:CARRIES]->(m) } = 1" in single_site_query, \
        "unique evidence = exactly one CARRIES edge to the site's modification (per-modification count)"
    assert "count(*) as n_carries" in multi_site_query and "WHERE n_carries > 1" in multi_site_query, \
        "multi-site features only form for >1 carries of the SAME modification"
