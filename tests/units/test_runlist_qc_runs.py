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

    def _create(self, n_samples, n_wells, specs=None, interval=0, scramble=False, rows_first=True):
        samples = pd.DataFrame(
            {"attribute": list(range(n_samples))},
            index=[f"20240101_kXeMa_{i}" for i in range(n_samples)],
        )
        plate = [[True] * n_wells] if rows_first else [[True] * (n_wells // 2)] * 2
        return RunListCreator(
            submission_tag="subm-1234",
            sample_list=samples,
            free_plate_positions=[plate],
            user=_StubUser(),
            scramble=scramble,
            rows_first=rows_first,
            add_user_initials=False,
            qc_standards=specs if specs is not None else [_qc("std1", "Digest-QC")],
            qc_interval=interval,
        ).create()

    def test_begin_and_end_qc_runs(self):
        runlist = self._create(4, 8)
        assert runlist.n_runs == 6
        assert runlist.runs[0].qc_standard_tag == "std1"
        assert runlist.runs[-1].qc_standard_tag == "std1"
        assert all(r.qc_standard_tag is None for r in runlist.runs[1:-1])
        assert [r.measurement_index for r in runlist.runs] == list(range(6))

    def test_qc_run_name_pattern(self):
        runlist = self._create(4, 8)
        for i, run in enumerate([runlist.runs[0], runlist.runs[-1]], start=1):
            parts = run.name.split("_")
            assert parts[0] == "20240101"
            assert parts[1] == "Digest-QC"
            assert parts[2] == str(i)
            assert len(parts[3]) == 4  # the random run tag
        assert all(r.sample_index is None and r.sample_tag is None
                   for r in (runlist.runs[0], runlist.runs[-1]))

    def test_intermediate_qc_runs_with_interval(self):
        # 5 samples, interval 2 -> (5-1)//2 = 2 intermediates after sample runs 2 and 4
        runlist = self._create(5, 12, interval=2)
        qc_indices = [r.measurement_index for r in runlist.runs if r.qc_standard_tag]
        assert qc_indices == [0, 3, 6, 8]  # begin, after 2 samples, after 4 samples, end
        assert runlist.n_runs == 9

    def test_interval_20_with_45_samples(self):
        runlist = self._create(45, 60, interval=20)
        qc_indices = [r.measurement_index for r in runlist.runs if r.qc_standard_tag]
        assert qc_indices == [0, 21, 42, 48]

    def test_no_intermediates_when_samples_not_above_interval(self):
        runlist = self._create(20, 30, interval=20)
        qc_indices = [r.measurement_index for r in runlist.runs if r.qc_standard_tag]
        assert qc_indices == [0, 21]

    def test_free_well_limit_drops_intermediates_first(self):
        # 4 samples, interval 2 -> desired 3 QCs, but only 2 free wells for QCs -> begin + end
        runlist = self._create(4, 6, interval=2)
        qc_indices = [r.measurement_index for r in runlist.runs if r.qc_standard_tag]
        assert qc_indices == [0, 5]

    def test_free_well_limit_keeps_begin_when_only_one_well(self):
        runlist = self._create(4, 5)
        qc_runs = [r for r in runlist.runs if r.qc_standard_tag]
        assert len(qc_runs) == 1
        assert qc_runs[0].measurement_index == 0

    def test_no_free_wells_means_no_qc_runs(self):
        runlist = self._create(4, 4)
        assert all(r.qc_standard_tag is None for r in runlist.runs)
        assert runlist.n_runs == 4

    def test_standards_are_cycled_in_measurement_order(self):
        runlist = self._create(4, 8, specs=[_qc("std1", "Digest-QC"), _qc("std2", "MS-QC")])
        assert runlist.runs[0].qc_standard_tag == "std1"
        assert runlist.runs[-1].qc_standard_tag == "std2"
        # names carry the prefix of the cycled standard
        assert runlist.runs[0].name.split("_")[1] == "Digest-QC"
        assert runlist.runs[-1].name.split("_")[1] == "MS-QC"

    def test_qc_runs_occupy_the_last_free_wells(self):
        # rows first, single row: samples take A1-A4, the QCs cluster in the last free wells
        runlist = self._create(4, 8)
        qc_positions = [r.position for r in runlist.runs if r.qc_standard_tag]
        assert qc_positions == ["A7", "A8"]
        # columns first (2 rows x 4 columns): fill order A1,B1,A2,B2,... -> QCs in the last column
        runlist = self._create(4, 8, rows_first=False)
        qc_positions = [r.position for r in runlist.runs if r.qc_standard_tag]
        assert qc_positions == ["A4", "B4"]

    def test_qc_runs_cluster_in_the_last_row(self):
        # rows first on a 2 row x 4 column plate: samples take A1-A4, the QCs cluster in row B
        samples = pd.DataFrame(
            {"attribute": list(range(4))},
            index=[f"20240101_kXeMa_{i}" for i in range(4)],
        )
        runlist = RunListCreator(
            submission_tag="subm-1234",
            sample_list=samples,
            free_plate_positions=[[[True] * 4, [True] * 4]],
            user=_StubUser(),
            scramble=False,
            rows_first=True,
            add_user_initials=False,
            qc_standards=[_qc("std1", "Digest-QC")],
            qc_interval=0,
        ).create()
        qc_positions = [r.position for r in runlist.runs if r.qc_standard_tag]
        assert qc_positions == ["B3", "B4"]
        sample_positions = [r.position for r in runlist.runs if not r.qc_standard_tag]
        assert sample_positions == ["A1", "A2", "A3", "A4"]

    def test_qc_runs_surround_scrambled_samples(self):
        runlist = self._create(6, 10, scramble=True)
        assert runlist.runs[0].qc_standard_tag == "std1"
        assert runlist.runs[-1].qc_standard_tag == "std1"
        assert all(r.qc_standard_tag is None for r in runlist.runs[1:-1])

    def test_missing_prefix_falls_back_to_qc(self):
        runlist = self._create(2, 4, specs=[_qc("std1", None)])
        assert runlist.runs[0].name.split("_")[1] == "QC"

    def test_no_qc_standards_leaves_runlist_unchanged(self):
        runlist = self._create(4, 4, specs=[])
        assert runlist.n_runs == 4
        assert all(r.qc_standard_tag is None for r in runlist.runs)

    def test_sample_runs_still_require_enough_wells(self):
        with pytest.raises(ValueError, match="smaller than the number of runs"):
            self._create(4, 3)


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
        assert "<-[:HAS_WELL]-(e:ModularProcedureExecution)-[:HAS_WELL]->(qcw:ExecutionWell)-[:USES_STANDARD]->(std_well:QCStandard)" in query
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

    def test_store_execution_design_links_input_qc_well_to_standard(self):
        from lib.database.neo4j.Procedures import Neo4JModularProcedures

        execution = self._execution()
        execution.input_wells.append(
            type(execution.input_wells[0])(position="B1", sample_tags=[], qc_standard_tag="std2"))
        design = self._design()
        design["input_keys"].add(("plt_in", "B1"))
        driver = _FakeDriver()
        procedures = Neo4JModularProcedures(driver)
        procedures._store_execution_design(
            execution_tag="ex1", execution=execution, design=design, wells_blocked=False)

        qc_calls = [c for c in driver.calls if "USES_STANDARD" in c["query"]]
        assert len(qc_calls) == 2  # one input well, one output well
        input_call = [c for c in qc_calls if "side : 'INPUT'" in c["query"]]
        assert len(input_call) == 1
        assert input_call[0]["params"]["qc_standard_tag"] == "std2"
        assert input_call[0]["params"]["position"] == "B1"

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
        input_query = [q for q in driver.queries if "side : 'INPUT'" in q and "RETURN {position" in q]
        assert len(input_query) == 1
        assert "qc_standard_tag: w.qc_standard_tag" in input_query[0]
