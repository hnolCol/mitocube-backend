import sys
from pathlib import Path

import pandas as pd
import pytest
from fastapi import HTTPException

SRC_DIR = Path(__file__).resolve().parents[2] / "src"
sys.path.insert(0, str(SRC_DIR))

from config.models.submissions.runs import (  # noqa: E402
    AnalyticRunModel,
    QCRunSpecModel,
    RunListModel,
    RunListRequestPropsModel,
)
from lib.data.runs.runs import RunListCreator  # noqa: E402
from lib.database.neo4j.QC import Neo4JQC  # noqa: E402
from lib.database.neo4j.Submission import Neo4JSubmissions  # noqa: E402


class _StubUser:
    tag = "abcd1234"
    firstname = "Jane"
    lastname = "Doe"
    email = "jane.doe@age.mpg.de"


def _sample_list(n=4):
    return pd.DataFrame(
        {"attribute": list(range(n))},
        index=[f"20240101_kXeMa_{i}" for i in range(n)],
    )


def _plate(n_wells):
    return [[True] * n_wells]


def _qc(tag, prefix):
    return QCRunSpecModel(qc_standard_tag=tag, prefix=prefix)


class TestRunListCreatorQCRuns:

    def test_qc_runs_appended_after_sample_runs_with_pattern_names(self):
        runlist = RunListCreator(
            submission_tag="subm-1234",
            sample_list=_sample_list(4),
            free_plate_positions=[_plate(8)],
            user=_StubUser(),
            scramble=False,
            add_user_initials=False,
            qc_standards=[_qc("std1", "Digest-QC"), _qc("std2", "MS-QC")],
        ).create()

        assert runlist.n_runs == 6
        sample_runs = runlist.runs[:4]
        qc_runs = runlist.runs[4:]
        assert all(r.qc_standard_tag is None for r in sample_runs)
        assert [r.qc_standard_tag for r in qc_runs] == ["std1", "std2"]
        # name pattern: YYYYMMDD_<prefix>_<index>_<run_tag>
        for i, run in enumerate(qc_runs, start=1):
            parts = run.name.split("_")
            assert parts[0] == "20240101"
            assert parts[1] == ("Digest-QC" if i == 1 else "MS-QC")
            assert parts[2] == str(i)
            assert len(parts[3]) == 4  # the random run tag
        # QC runs have no sample
        assert all(r.sample_index is None and r.sample_tag is None for r in qc_runs)
        # measurement indices continue after the sample runs
        assert [r.measurement_index for r in runlist.runs] == list(range(6))

    def test_qc_runs_occupy_the_next_free_wells_rows_first(self):
        runlist = RunListCreator(
            submission_tag="subm-1234",
            sample_list=_sample_list(4),
            free_plate_positions=[_plate(8)],
            user=_StubUser(),
            scramble=False,
            rows_first=True,
            qc_standards=[_qc("std1", "Digest-QC"), _qc("std2", "MS-QC")],
        ).create()
        positions = [r.position for r in runlist.runs]
        assert positions == ["A1", "A2", "A3", "A4", "A5", "A6"]

    def test_qc_runs_occupy_the_next_free_wells_columns_first(self):
        plate = [[True, True, True], [True, True, True]]  # 2 rows x 3 columns
        runlist = RunListCreator(
            submission_tag="subm-1234",
            sample_list=_sample_list(4),
            free_plate_positions=[plate],
            user=_StubUser(),
            scramble=False,
            rows_first=False,
            qc_standards=[_qc("std1", "Digest-QC"), _qc("std2", "MS-QC")],
        ).create()
        positions = [r.position for r in runlist.runs]
        assert positions == ["A1", "B1", "A2", "B2", "A3", "B3"]

    def test_qc_runs_are_not_scrambled(self):
        runlist = RunListCreator(
            submission_tag="subm-1234",
            sample_list=_sample_list(4),
            free_plate_positions=[_plate(8)],
            user=_StubUser(),
            scramble=True,
            qc_standards=[_qc("std1", "Digest-QC"), _qc("std2", "MS-QC")],
        ).create()
        qc_runs = runlist.runs[-2:]
        assert [r.qc_standard_tag for r in qc_runs] == ["std1", "std2"]
        assert [r.measurement_index for r in qc_runs] == [4, 5]

    def test_duplicate_standard_tags_create_multiple_qc_runs(self):
        runlist = RunListCreator(
            submission_tag="subm-1234",
            sample_list=_sample_list(2),
            free_plate_positions=[_plate(6)],
            user=_StubUser(),
            scramble=False,
            qc_standards=[_qc("std1", "Digest-QC"), _qc("std1", "Digest-QC"), _qc("std1", "Digest-QC")],
        ).create()
        qc_runs = runlist.runs[2:]
        assert len(qc_runs) == 3
        assert all(r.qc_standard_tag == "std1" for r in qc_runs)
        assert [r.name.split("_")[2] for r in qc_runs] == ["1", "2", "3"]

    def test_missing_prefix_falls_back_to_qc(self):
        runlist = RunListCreator(
            submission_tag="subm-1234",
            sample_list=_sample_list(2),
            free_plate_positions=[_plate(4)],
            user=_StubUser(),
            scramble=False,
            qc_standards=[_qc("std1", None)],
        ).create()
        assert runlist.runs[-1].name.split("_")[1] == "QC"

    def test_free_well_validation_includes_qc_runs(self):
        with pytest.raises(ValueError, match="including 3 QC runs"):
            RunListCreator(
                submission_tag="subm-1234",
                sample_list=_sample_list(4),
                free_plate_positions=[_plate(6)],  # 4 samples + 3 QC = 7 > 6
                user=_StubUser(),
                scramble=False,
                qc_standards=[_qc("std1", "P"), _qc("std2", "P"), _qc("std3", "P")],
            ).create()

    def test_no_qc_standards_leaves_runlist_unchanged(self):
        runlist = RunListCreator(
            submission_tag="subm-1234",
            sample_list=_sample_list(4),
            free_plate_positions=[_plate(4)],
            user=_StubUser(),
            scramble=False,
        ).create()
        assert runlist.n_runs == 4
        assert all(r.qc_standard_tag is None for r in runlist.runs)


class _FakeResult:
    def __init__(self, records):
        self.records = records


class _FakeDriver:
    def __init__(self, records=None):
        self.calls = []
        self.records = records if records is not None else [1]

    def execute_query(self, query, routing_=None, result_transformer_=None, **params):
        self.calls.append({"query": query, "params": params})
        return _FakeResult(self.records)

    @property
    def queries(self):
        return [c["query"] for c in self.calls]


def _runlist_with_qc():
    return RunListModel(
        submission_tag="subm-1234",
        n_runs=3,
        n_plates=1,
        n_fractions=0,
        scrambled=False,
        runs=[
            AnalyticRunModel(name="20240101_kXeMa_0_ab12", tag="t0", measurement_index=0,
                             plate_index=0, column_index=0, row_index=0, position="A1",
                             aggregated_samples=[], sample_index=0, fraction_index=0, plate_tag="plt1"),
            AnalyticRunModel(name="20240101_kXeMa_1_cd34", tag="t1", measurement_index=1,
                             plate_index=0, column_index=1, row_index=0, position="A2",
                             aggregated_samples=[], sample_index=1, fraction_index=0, plate_tag="plt1"),
            AnalyticRunModel(name="20240101_Digest-QC_1_ef56", tag="t2", measurement_index=2,
                             plate_index=0, column_index=2, row_index=0, position="A3",
                             aggregated_samples=[], sample_index=None, fraction_index=None,
                             plate_tag="plt1", qc_standard_tag="std1"),
        ],
    )


class TestInsertRunlistQCLinks:

    def test_create_run_includes_qc_standard_tag(self):
        driver = _FakeDriver()
        submissions = Neo4JSubmissions(driver, None, None, None)
        submissions.insert_runlist(submission_tag="subm-1234", runlist=_runlist_with_qc(), user_tag="abcd1234")
        create_queries = [q for q in driver.queries if "CREATE (r:Run" in q]
        assert len(create_queries) == 1
        assert "qc_standard_tag: run.qc_standard_tag" in create_queries[0]

    def test_uses_standard_links_created_for_qc_runs(self):
        driver = _FakeDriver()
        submissions = Neo4JSubmissions(driver, None, None, None)
        submissions.insert_runlist(submission_tag="subm-1234", runlist=_runlist_with_qc(), user_tag="abcd1234")
        qc_queries = [q for q in driver.queries if "USES_STANDARD" in q]
        assert len(qc_queries) == 1
        assert "MERGE (r)-[:USES_STANDARD]->(std)" in qc_queries[0]
        call = [c for c in driver.calls if "USES_STANDARD" in c["query"]][0]
        # deterministic run tags are {rl_tag}-{measurement_index}; only the QC run is linked
        assert call["params"]["links"] == [{"run_tag": call["params"]["rl_tag"] + "-2", "qc_standard_tag": "std1"}]

    def test_no_qc_runs_means_no_uses_standard_query(self):
        runlist = _runlist_with_qc()
        runlist.runs = runlist.runs[:2]
        runlist.n_runs = 2
        driver = _FakeDriver()
        submissions = Neo4JSubmissions(driver, None, None, None)
        submissions.insert_runlist(submission_tag="subm-1234", runlist=runlist, user_tag="abcd1234")
        assert not any("USES_STANDARD" in q for q in driver.queries)


class TestGetStandardsOfSubmission:

    def test_query_covers_runlists_and_execution_wells(self):
        driver = _FakeDriver(records=[])
        qc = Neo4JQC(driver)
        assert qc.get_standards_of_submission(submission_tag="subm-1234") == []
        query = driver.queries[0]
        assert "(sub)-[:HAS_RUNLIST]->(rl:RunList)-[:HAS_RUN]->(r:Run)-[:USES_STANDARD]->(std_run:QCStandard)" in query
        assert "(sub)-[:HAS_SAMPLE]->(s:Sample)-[:IN_WELL]->(w:ExecutionWell)-[:USES_STANDARD]->(std_well:QCStandard)" in query
        assert driver.calls[0]["params"]["submission_tag"] == "subm-1234"

    def test_results_are_mapped_to_response_models(self):
        driver = _FakeDriver(records=[{"standard": {"tag": "std1", "name": "HeLa", "vendor": "Thermo",
                                                     "prefix": "Digest-QC", "condition_application_tags": ["ca1"]}}])
        qc = Neo4JQC(driver)
        standards = qc.get_standards_of_submission(submission_tag="subm-1234")
        assert len(standards) == 1
        assert standards[0].tag == "std1"
        assert standards[0].prefix == "Digest-QC"
        assert standards[0].condition_application_tags == ["ca1"]


class TestRunlistRouterQCStandards:

    def _fake_db(self, standards):
        class FakeQC:
            def get_standards(self, vendor=None):
                return standards

        class FakeSamples:
            def get_sample_list(self, submission_tag):
                return _sample_list(2)

        class FakeDB:
            qc = FakeQC()
            samples = FakeSamples()

        return FakeDB()

    def test_unknown_qc_standard_returns_404(self, monkeypatch):
        from routers.submission import submission as submission_router
        from config.models.performance import QCStandardResponseModel

        monkeypatch.setattr(submission_router, "check_submission_access", lambda **kwargs: True)
        db = self._fake_db([QCStandardResponseModel(tag="std1", name="HeLa", vendor="Thermo")])
        props = RunListRequestPropsModel(free_plate_positions=[_plate(4)], qc_standard_tags=["std1", "nope"])
        with pytest.raises(HTTPException) as exc:
            submission_router.create_submission_runlist(
                submission_tag="subm-1234", runlist_props=props, user=_StubUser(), db=db)
        assert exc.value.status_code == 404
        assert "nope" in exc.value.detail

    def test_qc_standards_are_resolved_with_prefix_and_passed_to_creator(self, monkeypatch):
        from routers.submission import submission as submission_router
        from config.models.performance import QCStandardResponseModel

        monkeypatch.setattr(submission_router, "check_submission_access", lambda **kwargs: True)
        captured = {}

        class FakeCreator:
            def __init__(self, **kwargs):
                captured.update(kwargs)

            def create(self):
                return RunListModel(submission_tag="subm-1234", n_runs=2, n_plates=1,
                                    n_fractions=0, scrambled=False, runs=[])

        monkeypatch.setattr(submission_router, "RunListCreator", FakeCreator)

        class FakeSubmissions:
            def insert_runlist(self, submission_tag, runlist, user_tag):
                return "rl1"

            def get_runlist(self, submission_tag, rl_tag):
                return None

        db = self._fake_db([
            QCStandardResponseModel(tag="std1", name="HeLa", vendor="Thermo", prefix="Digest-QC"),
            QCStandardResponseModel(tag="std2", name="BSA", vendor="Sigma", prefix="MS-QC"),
        ])
        db.submissions = FakeSubmissions()

        props = RunListRequestPropsModel(free_plate_positions=[_plate(4)], qc_standard_tags=["std1", "std2", "std1"])
        response = submission_router.create_submission_runlist(
            submission_tag="subm-1234", runlist_props=props, user=_StubUser(), db=db)

        qc_standards = captured["qc_standards"]
        assert [s.qc_standard_tag for s in qc_standards] == ["std1", "std2", "std1"]
        assert [s.prefix for s in qc_standards] == ["Digest-QC", "MS-QC", "Digest-QC"]
        assert "qc_standard_tags" not in captured  # excluded from the model_dump passthrough
        assert response.tag == "rl1"


class TestProcedureExecutionQCWells:

    def _execution(self):
        from config.models.procedures import (
            ExecutionInputWellModel,
            ExecutionOutputWellModel,
            InsertProcedureExecutionModel,
        )
        return InsertProcedureExecutionModel(
            input_plate_tag="plt_in",
            output_plate_tag="plt_out",
            input_wells=[ExecutionInputWellModel(position="A1", sample_tags=["smp1"], output_positions=["A1"])],
            output_wells=[
                ExecutionOutputWellModel(position="A1", condition_application_tags=["ca1"]),
                ExecutionOutputWellModel(position="B1", qc_standard_tag="std1"),
            ],
        )

    def _design(self):
        return {
            "responsible_user_tag": "abcd1234",
            "input_plates": ["plt_in"],
            "output_plates": ["plt_out"],
            "input_keys": {("plt_in", "A1")},
            "output_keys": {("plt_out", "A1"), ("plt_out", "B1")},
            "output_well_samples": {("plt_out", "A1"): {"smp1"}, ("plt_out", "B1"): set()},
            "all_metrics": [],
        }

    def test_store_execution_design_links_qc_well_to_standard(self):
        from lib.database.neo4j.Procedures import Neo4JModularProcedures

        driver = _FakeDriver()
        procedures = Neo4JModularProcedures(driver)
        procedures._store_execution_design(
            execution_tag="ex1", execution=self._execution(), design=self._design(), wells_blocked=False)

        qc_calls = [c for c in driver.calls if "USES_STANDARD" in c["query"]]
        assert len(qc_calls) == 1
        call = qc_calls[0]
        assert "SET w.qc_standard_tag = $qc_standard_tag" in call["query"]
        assert "MERGE (w)-[:USES_STANDARD]->(std)" in call["query"]
        assert call["params"]["qc_standard_tag"] == "std1"
        assert call["params"]["position"] == "B1"
        assert call["params"]["plate_tag"] == "plt_out"

    def test_store_execution_design_without_qc_wells_issues_no_qc_query(self):
        from lib.database.neo4j.Procedures import Neo4JModularProcedures

        execution = self._execution()
        execution.output_wells = execution.output_wells[:1]  # only the sample well
        driver = _FakeDriver()
        procedures = Neo4JModularProcedures(driver)
        procedures._store_execution_design(
            execution_tag="ex1", execution=execution, design=self._design(), wells_blocked=False)
        assert not any("USES_STANDARD" in c["query"] for c in driver.calls)

    def test_get_execution_reads_qc_standard_tag(self):
        from lib.database.neo4j.Procedures import Neo4JModularProcedures

        driver = _FakeDriver(records=[])
        procedures = Neo4JModularProcedures(driver)
        # get_execution raises KeyError when the execution does not exist; use a driver that
        # reports existence and returns no wells
        class ExistsDriver(_FakeDriver):
            def execute_query(self, query, routing_=None, result_transformer_=None, **params):
                self.calls.append({"query": query, "params": params})
                if "EXISTS" in query:
                    return [True]  # Result.value transformer yields a plain list
                if "as execution" in query:
                    return [{"execution": {"tag": "ex1", "procedure_tag": "proc1", "user_tag": "abcd1234",
                                           "status": "DRAFT", "wells_blocked": False}}]
                return []  # Result.data transformer yields a plain list of rows

        driver = ExistsDriver()
        procedures = Neo4JModularProcedures(driver)
        procedures.get_execution(execution_tag="ex1")
        output_query = [q for q in driver.queries if "side : 'OUTPUT'" in q and "RETURN {position" in q]
        assert len(output_query) == 1
        assert "qc_standard_tag: w.qc_standard_tag" in output_query[0]
