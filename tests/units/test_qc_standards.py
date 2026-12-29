import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

SRC_DIR = Path(__file__).resolve().parents[2] / "src"
sys.path.insert(0, str(SRC_DIR))

import app as backend_app  # noqa: E402

from config.models.performance import (  # noqa: E402
    QCRunInsertModel,
    QCPrecursorInsertModel,
    QCStandardInsertModel,
    QCStandardResponseModel,
    QCStandardUpdateModel,
)
from lib.database.neo4j.QC import Neo4JQC  # noqa: E402
from routers.performance import runs as runs_router  # noqa: E402
from routers.performance import standards as standards_router  # noqa: E402
from services.encryption import create_hierarchical_hash  # noqa: E402


class FakeResult:
    def __init__(self, records):
        self.records = records


class FakeDriver:
    """Records all executed queries and returns canned records."""

    def __init__(self, records=None):
        self.calls = []
        self.records = records if records is not None else [1]

    def execute_query(self, query, routing_=None, result_transformer_=None, **params):
        self.calls.append({"query": query, "params": params})
        return FakeResult(self.records)

    @property
    def queries(self):
        return [c["query"] for c in self.calls]


def make_run(**overrides):
    base = dict(
        tag="run-1",
        instrument_name_tag="ms-1",
        user_tag="user-1",
        qc_standard_tag="std-1",
        rt_peptides={},
        quant_proteins=100,
        quant_peptides=1000,
        quant_precursors=2000,
        quant_protein_groups=100,
    )
    base.update(overrides)
    return QCRunInsertModel(**base)


class TestQCStandardModels:

    def test_insert_model_requires_name_and_vendor(self):
        with pytest.raises(Exception):
            QCStandardInsertModel(name="HeLa digest")
        with pytest.raises(Exception):
            QCStandardInsertModel(vendor="Thermo")

    def test_insert_model_optional_fields(self):
        std = QCStandardInsertModel(name="HeLa digest", vendor="Thermo")
        assert std.description is None
        assert std.prefix is None
        std = QCStandardInsertModel(name="HeLa digest", vendor="Thermo", description="d", prefix="Digest-QC")
        assert std.description == "d"
        assert std.prefix == "Digest-QC"

    def test_update_model_exclude_unset(self):
        assert QCStandardUpdateModel().model_dump(exclude_unset=True) == {}
        assert QCStandardUpdateModel(description="new").model_dump(exclude_unset=True) == {"description": "new"}
        assert QCStandardUpdateModel(description=None).model_dump(exclude_unset=True) == {"description": None}
        assert QCStandardUpdateModel(prefix="MS-QC").model_dump(exclude_unset=True) == {"prefix": "MS-QC"}

    def test_tag_hash_is_deterministic_and_identity_based(self):
        tag1 = create_hierarchical_hash(data={"name": "HeLa digest", "vendor": "Thermo"})
        tag2 = create_hierarchical_hash(data={"name": "HeLa digest", "vendor": "Thermo"})
        assert tag1 == tag2
        assert tag1 != create_hierarchical_hash(data={"name": "HeLa digest", "vendor": "Other"})
        assert tag1 != create_hierarchical_hash(data={"name": "BSA", "vendor": "Thermo"})


class TestNeo4JQCStandards:

    def test_insert_standard_returns_hash_tag(self):
        driver = FakeDriver()
        qc = Neo4JQC(driver)
        std = QCStandardInsertModel(name="HeLa digest", vendor="Thermo", description="d", prefix="Digest-QC")
        tag = qc.insert_standard(standard=std)
        assert tag == create_hierarchical_hash(data={"name": "HeLa digest", "vendor": "Thermo"})
        assert len(driver.calls) == 1
        query = driver.queries[0]
        assert "MERGE (std:QCStandard {tag : $tag})" in query
        assert "ON CREATE SET" in query
        assert driver.calls[0]["params"]["tag"] == tag
        assert driver.calls[0]["params"]["props"] == {"name": "HeLa digest", "vendor": "Thermo", "description": "d", "prefix": "Digest-QC"}

    def test_insert_standard_excludes_none_props(self):
        driver = FakeDriver()
        qc = Neo4JQC(driver)
        qc.insert_standard(standard=QCStandardInsertModel(name="HeLa digest", vendor="Thermo"))
        assert driver.calls[0]["params"]["props"] == {"name": "HeLa digest", "vendor": "Thermo"}

    def test_update_standard_sets_only_provided_fields(self):
        driver = FakeDriver(records=[1])
        qc = Neo4JQC(driver)
        assert qc.update_standard(tag="std-1", standard=QCStandardUpdateModel(description="new")) is True
        assert len(driver.calls) == 1
        assert "SET std += $props" in driver.queries[0]
        assert driver.calls[0]["params"]["props"] == {"description": "new"}

    def test_update_standard_clears_explicit_null(self):
        driver = FakeDriver(records=[1])
        qc = Neo4JQC(driver)
        qc.update_standard(tag="std-1", standard=QCStandardUpdateModel(description=None))
        assert driver.calls[0]["params"]["props"] == {"description": None}

    def test_update_standard_without_fields_checks_existence(self):
        driver = FakeDriver(records=[True])
        qc = Neo4JQC(driver)
        assert qc.update_standard(tag="std-1", standard=QCStandardUpdateModel()) is True
        assert len(driver.calls) == 1
        assert "count(std) > 0" in driver.queries[0]

    def test_update_standard_returns_false_when_missing(self):
        driver = FakeDriver(records=[0])
        qc = Neo4JQC(driver)
        assert qc.update_standard(tag="std-1", standard=QCStandardUpdateModel(prefix="x")) is False

    def test_set_condition_applications_empty_removes_links_only(self):
        driver = FakeDriver()
        qc = Neo4JQC(driver)
        assert qc.set_standard_condition_applications(tag="std-1", condition_application_tags=[]) is True
        assert len(driver.calls) == 1
        assert "DELETE r" in driver.queries[0]
        assert "UNWIND" not in driver.queries[0]

    def test_set_condition_applications_replaces_links(self):
        driver = FakeDriver()
        qc = Neo4JQC(driver)
        assert qc.set_standard_condition_applications(tag="std-1", condition_application_tags=["ca-1", "ca-2"]) is True
        assert len(driver.calls) == 2
        assert "DELETE r" in driver.queries[0]
        assert "UNWIND $condition_application_tags" in driver.queries[1]
        assert "MERGE (std)-[:HAS_APPLICATION]->(ca)" in driver.queries[1]
        assert driver.calls[1]["params"]["condition_application_tags"] == ["ca-1", "ca-2"]

    def test_delete_standard_detaches_condition_application_links(self):
        driver = FakeDriver(records=[1])
        qc = Neo4JQC(driver)
        assert qc.delete_standard(tag="std-1") is True
        assert "DETACH DELETE std" in driver.queries[0]
        assert "WHERE NOT ()-[:USED_STANDARD]->(std)" in driver.queries[0]

    def test_get_standards_includes_condition_application_tags(self):
        driver = FakeDriver(records=[{"standard": {"tag": "std-1", "name": "HeLa", "vendor": "Thermo", "condition_application_tags": ["ca-1"]}}])
        qc = Neo4JQC(driver)
        standards = qc.get_standards()
        assert len(standards) == 1
        assert standards[0].tag == "std-1"
        assert standards[0].condition_application_tags == ["ca-1"]
        assert "collect(ca.tag)" in driver.queries[0]

    def test_get_standards_vendor_filter(self):
        driver = FakeDriver(records=[])
        qc = Neo4JQC(driver)
        qc.get_standards(vendor="Thermo")
        assert "WHERE std.vendor = $vendor" in driver.queries[0]
        assert driver.calls[0]["params"]["vendor"] == "Thermo"


class TestNeo4JQCRunInsert:

    def test_minimal_run_issues_single_query_with_standard_ca_copy(self):
        driver = FakeDriver()
        qc = Neo4JQC(driver)
        assert qc.insert(performance_run=make_run()) is True
        assert len(driver.calls) == 1
        query = driver.queries[0]
        assert "MERGE (qc:QCRun" in query
        assert "MERGE (qc)-[:USED_STANDARD]->(std)" in query
        assert "OPTIONAL MATCH (std)-[:HAS_APPLICATION]->(std_ca:ConditionApplication)" in query
        assert "FOREACH (ca IN standard_cas | MERGE (qc)-[r_std:HAS_APPLICATION]->(ca)" in query

    def test_run_with_collections_issues_guarded_queries(self):
        driver = FakeDriver()
        qc = Neo4JQC(driver)
        run = make_run(
            rt_peptides={"pep-1": 12.5},
            condition_application_tags=["ca-1"],
            qc_precursors=[QCPrecursorInsertModel(precursor_tag="pre-1", value=1.0, score=0.9, retention_time=12.5)],
        )
        assert qc.insert(performance_run=run) is True
        assert len(driver.calls) == 4
        queries = driver.queries
        assert "UNWIND $condition_applications" in queries[1]
        assert "UNWIND $peptides" in queries[2]
        assert "UNWIND $precursors" in queries[3]
        assert driver.calls[1]["params"]["run_tag"] == "run-1"
        assert driver.calls[3]["params"]["precursors"] == [{"tag": "pre-1", "value": 1.0, "score": 0.9, "retention_time": 12.5}]

    def test_run_with_only_precursors_still_writes_them(self):
        """Empty condition applications must not skip the precursor write."""
        driver = FakeDriver()
        qc = Neo4JQC(driver)
        run = make_run(qc_precursors=[QCPrecursorInsertModel(precursor_tag="pre-1", value=1.0)])
        assert qc.insert(performance_run=run) is True
        assert len(driver.calls) == 2
        assert "UNWIND $precursors" in driver.queries[1]

    def test_run_with_group_attr_writes_attribute_values(self):
        driver = FakeDriver()
        qc = Neo4JQC(driver)
        with pytest.warns(DeprecationWarning):
            run = make_run(group_attr={"att_column": ["col-1"]})
            assert qc.insert(performance_run=run) is True
        assert len(driver.calls) == 2
        assert "UNWIND $attribute_values" in driver.queries[1]
        assert driver.calls[1]["params"]["attribute_values"] == [{"tag": "att_column", "value": "col-1"}]


class FakeQC:
    def __init__(self, standards=None, exists=True, delete_result=True):
        self.standards = standards or []
        self.exists_result = exists
        self.delete_result = delete_result
        self.updated = []
        self.linked = []
        self.inserted = []

    def standard_exists(self, tag):
        return self.exists_result

    def get_standards(self, vendor=None):
        return [s for s in self.standards if vendor is None or s.vendor == vendor]

    def insert_standard(self, standard):
        self.inserted.append(standard)
        return "hashed-tag"

    def update_standard(self, tag, standard):
        self.updated.append((tag, standard))
        return True

    def set_standard_condition_applications(self, tag, condition_application_tags):
        self.linked.append((tag, condition_application_tags))
        return True

    def delete_standard(self, tag):
        return self.delete_result


class FakeConditionApplications:
    def __init__(self, existing_tags=None):
        self.existing_tags = existing_tags or set()

    def exists(self, tag):
        return tag in self.existing_tags


class FakeDB:
    def __init__(self, qc=None, condition_applications=None):
        self.qc = qc or FakeQC()
        self.condition_applications = condition_applications or FakeConditionApplications()


class TestStandardsRouter:

    def test_get_standards_forwards_vendor(self):
        db = FakeDB()
        result = standards_router.get_standards(vendor="Thermo", user=None, db=db)
        assert result == []

    def test_get_standard_by_tag(self):
        std = QCStandardResponseModel(tag="std-1", name="HeLa", vendor="Thermo")
        db = FakeDB(qc=FakeQC(standards=[std]))
        assert standards_router.get_standard(standard_tag="std-1", user=None, db=db).tag == "std-1"
        with pytest.raises(HTTPException) as exc:
            standards_router.get_standard(standard_tag="nope", user=None, db=db)
        assert exc.value.status_code == 404

    def test_insert_standard_returns_tag(self):
        db = FakeDB()
        tag = standards_router.insert_standard(
            standard=QCStandardInsertModel(name="HeLa", vendor="Thermo"), user=None, db=db)
        assert tag == "hashed-tag"
        assert len(db.qc.inserted) == 1

    def test_update_standard_404_when_missing(self):
        db = FakeDB(qc=FakeQC(exists=False))
        with pytest.raises(HTTPException) as exc:
            standards_router.update_standard(standard_tag="std-1", standard=QCStandardUpdateModel(prefix="x"), user=None, db=db)
        assert exc.value.status_code == 404

    def test_update_standard_success(self):
        db = FakeDB()
        assert standards_router.update_standard(
            standard_tag="std-1", standard=QCStandardUpdateModel(prefix="MS-QC"), user=None, db=db) is True
        assert db.qc.updated[0][0] == "std-1"
        assert db.qc.updated[0][1].prefix == "MS-QC"

    def test_set_condition_applications_404_when_standard_missing(self):
        db = FakeDB(qc=FakeQC(exists=False))
        with pytest.raises(HTTPException) as exc:
            standards_router.set_standard_condition_applications(
                standard_tag="std-1", condition_application_tags=["ca-1"], user=None, db=db)
        assert exc.value.status_code == 404

    def test_set_condition_applications_404_when_ca_missing(self):
        db = FakeDB(condition_applications=FakeConditionApplications(existing_tags={"ca-1"}))
        with pytest.raises(HTTPException) as exc:
            standards_router.set_standard_condition_applications(
                standard_tag="std-1", condition_application_tags=["ca-1", "ca-2"], user=None, db=db)
        assert exc.value.status_code == 404
        assert "ca-2" in exc.value.detail

    def test_set_condition_applications_success(self):
        db = FakeDB(condition_applications=FakeConditionApplications(existing_tags={"ca-1", "ca-2"}))
        assert standards_router.set_standard_condition_applications(
            standard_tag="std-1", condition_application_tags=["ca-1", "ca-2"], user=None, db=db) is True
        assert db.qc.linked == [("std-1", ["ca-1", "ca-2"])]

    def test_set_condition_applications_empty_list(self):
        db = FakeDB()
        assert standards_router.set_standard_condition_applications(
            standard_tag="std-1", condition_application_tags=[], user=None, db=db) is True
        assert db.qc.linked == [("std-1", [])]

    def test_delete_standard_404_when_missing(self):
        db = FakeDB(qc=FakeQC(exists=False))
        with pytest.raises(HTTPException) as exc:
            standards_router.delete_standard(standard_tag="std-1", user=None, db=db)
        assert exc.value.status_code == 404

    def test_delete_standard_409_when_in_use(self):
        db = FakeDB(qc=FakeQC(delete_result=False))
        with pytest.raises(HTTPException) as exc:
            standards_router.delete_standard(standard_tag="std-1", user=None, db=db)
        assert exc.value.status_code == 409

    def test_delete_standard_success(self):
        db = FakeDB()
        assert standards_router.delete_standard(standard_tag="std-1", user=None, db=db) is True


class TestRunsRouter:

    def test_insert_run_404_when_standard_missing(self):
        db = FakeDB(qc=FakeQC(exists=False))
        with pytest.raises(HTTPException) as exc:
            runs_router.insert_performance_run(run=make_run(), user=None, db=db)
        assert exc.value.status_code == 404

    def test_insert_run_success(self):
        class FakeQCRuns(FakeQC):
            def insert(self, performance_run):
                self.inserted.append(performance_run)
                return True

        db = FakeDB(qc=FakeQCRuns())
        assert runs_router.insert_performance_run(run=make_run(), user=None, db=db) is True
        assert len(db.qc.inserted) == 1


class TestAppRegistration:

    def test_runs_router_registered_in_app(self):
        assert hasattr(backend_app, "performance_runs")
        assert backend_app.performance_runs is runs_router
        assert backend_app.performance_runs in backend_app.router_sources

    def test_qc_route_paths(self):
        run_paths = {getattr(r, "path", None) for r in runs_router.router.routes}
        assert "/api/performance/runs" in run_paths
        assert "/api/performance/runs/count" in run_paths
        assert "/api/performance/runs/insert" in run_paths
        assert "/api/performance/runs/{run_tag}" in run_paths
        assert "/api/performance/runs/{run_tag}/precursors" in run_paths
        assert "/api/performance/rt_drift/{precursor_tag}" in run_paths
        standard_paths = {getattr(r, "path", None) for r in standards_router.router.routes}
        assert "/api/standards" in standard_paths
        assert "/api/standards/insert" in standard_paths
        assert "/api/standards/{standard_tag}" in standard_paths
        assert "/api/standards/{standard_tag}/condition_applications" in standard_paths
        assert "/api/standards/types" not in standard_paths
