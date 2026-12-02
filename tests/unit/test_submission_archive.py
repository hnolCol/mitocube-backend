"""
Unit tests for the per-submission archive zip service.
"""

import sys
sys.path.insert(0, "src")

import io
import zipfile

import pytest

import services.submission_archive as submission_archive
from services.submission_archive import build_submission_archive_zip, markdown_to_html


REPORT_MARKDOWN = """# sub-1 report

| State | Date |
|---|---|
| Data complete | 2025-01-01 |

Some **bold** and `code` text.
"""


SAMPLE_ROWS = [
    {"sample_name": "s1", "sample_tag": "sub-1|s1", "replicate": 1, "genotype": "WT", "att_environment": "env_a"},
    {"sample_name": "s2", "sample_tag": "sub-1|s2", "replicate": 1, "genotype": "KO", "att_environment": "env_b"},
]


class FakeSamplesDB:
    def get_samples_export_data(self, submission_tag, include_sample_name=True):
        class Df:
            @staticmethod
            def to_dict(orient="records"):
                assert orient == "records"
                return SAMPLE_ROWS
        return Df()


class FakeDB:
    samples = FakeSamplesDB()


@pytest.fixture
def archive_bytes(monkeypatch):
    monkeypatch.setattr(
        submission_archive, "export_submission_to_markdown",
        lambda submission_tag, db: REPORT_MARKDOWN
    )
    return build_submission_archive_zip(submission_tag="sub-1", db=FakeDB())


def _names(archive_bytes):
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        return archive.namelist()


def test_archive_contains_root_folder(archive_bytes):
    assert "sub-1/" in _names(archive_bytes)


def test_archive_contains_configured_folders(archive_bytes):
    names = _names(archive_bytes)
    for folder in [
        "sub-1/01_study/",
        "sub-1/02_samples/",
        "sub-1/03_raw/",
        "sub-1/03_raw/00_ms/",
        "sub-1/03_raw/01_protein_measure/",
        "sub-1/04_processed/",
        "sub-1/05_results/",
        "sub-1/06_pipeline/",
        "sub-1/07_analysis_note/",
        "sub-1/zzz_archive/",
    ]:
        assert folder in names


def test_archive_contains_readme_and_report(archive_bytes):
    names = _names(archive_bytes)
    for name in [
        "sub-1/README.md",
        "sub-1/README.html",
        "sub-1/submission_report.md",
        "sub-1/submission_report.html",
    ]:
        assert name in names


def test_readme_contains_submission_tag(archive_bytes):
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        readme = archive.read("sub-1/README.md").decode("utf-8")
    assert "sub-1" in readme
    assert "{submission_tag}" not in readme


def test_report_markdown_is_included(archive_bytes):
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        report = archive.read("sub-1/submission_report.md").decode("utf-8")
    assert report == REPORT_MARKDOWN


def test_sample_list_matches_samples_page_download(archive_bytes):
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        sample_list = archive.read("sub-1/02_samples/sample_list.txt").decode("utf-8")
    lines = sample_list.split("\n")
    assert lines[0].split("\t") == ["sample_name", "sample_tag", "replicate", "genotype", "att_environment"]
    assert lines[1].split("\t") == ["s1", "sub-1|s1", "1", "WT", "env_a"]
    assert lines[2].split("\t") == ["s2", "sub-1|s2", "1", "KO", "env_b"]


def test_build_sample_list_tsv_orders_fixed_columns_first():
    tsv = submission_archive.build_sample_list_tsv([
        {"att_environment": "env_a", "sample_tag": "sub-1|s1"},
    ])
    lines = tsv.split("\n")
    assert lines[0].split("\t") == ["sample_tag", "att_environment"]
    assert lines[1].split("\t") == ["sub-1|s1", "env_a"]


def test_build_sample_list_tsv_empty():
    assert submission_archive.build_sample_list_tsv([]) == ""


def test_zip_is_valid(archive_bytes):
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        assert archive.testzip() is None


def test_markdown_to_html_renders_headings_tables_and_inline():
    html = markdown_to_html(REPORT_MARKDOWN, "sub-1 report")
    assert "<h1>sub-1 report</h1>" in html
    assert "<table>" in html
    assert "<th>State</th>" in html
    assert "<strong>bold</strong>" in html
    assert "<code>code</code>" in html
    assert "<!DOCTYPE html>" in html
