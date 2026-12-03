"""
Unit tests for the per-submission archive zip service and settings.
"""

import sys
sys.path.insert(0, "src")

import io
import zipfile

import pytest

import services.submission_archive as submission_archive
from services.submission_archive import build_submission_archive_zip, markdown_to_html
from config.settings.submission_archive import SubmissionArchive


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


class FakeSubmissionsDB:
    def get_proteomes(self, tag):
        return ["proteome_mouse"]


class FakeSequencesDB:
    def get_submission_sequences(self, submission_tag):
        from config.models.submissions.sequences import SubmissionSequenceResponseModel
        return [SubmissionSequenceResponseModel(tag="seq_abc123", name="transgene GFP",
                                                sequence="MVSKGEEELSKGIEEF", length=16)]


class FakeDB:
    samples = FakeSamplesDB()
    submissions = FakeSubmissionsDB()
    sequences = FakeSequencesDB()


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
        "sub-1/00_study/",
        "sub-1/01_samples/",
        "sub-1/01_samples/00_metadata/",
        "sub-1/01_samples/01_preparation/",
        "sub-1/02_raw_data/",
        "sub-1/03_processed/",
        "sub-1/04_results/",
        "sub-1/05_pipeline/",
        "sub-1/06_analysis_note/",
        "sub-1/zzz_archive/",
    ]:
        assert folder in names


def test_archive_contains_readme_and_report(archive_bytes):
    names = _names(archive_bytes)
    for name in [
        "sub-1/README.md",
        "sub-1/README.html",
        "sub-1/00_study/submission_report.md",
        "sub-1/00_study/submission_report.html",
        "sub-1/03_processed/config.yml",
        "sub-1/01_samples/00_metadata/sample_list.txt",
    ]:
        assert name in names


def test_readme_contains_submission_tag(archive_bytes):
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        readme = archive.read("sub-1/README.md").decode("utf-8")
    assert "sub-1" in readme
    assert "{submission_tag}" not in readme


def test_report_markdown_is_included(archive_bytes):
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        report = archive.read("sub-1/00_study/submission_report.md").decode("utf-8")
    assert report == REPORT_MARKDOWN


def test_proteome_config_lists_proteome_tags(archive_bytes):
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        config = archive.read("sub-1/03_processed/config.yml").decode("utf-8")
    assert "proteome_tags:" in config
    assert "- proteome_mouse" in config


def test_sequences_are_exported_to_config_and_fasta(archive_bytes):
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        config = archive.read("sub-1/03_processed/config.yml").decode("utf-8")
        fasta = archive.read("sub-1/03_processed/submission_sequences.fasta").decode("utf-8")
    assert "sequences:" in config
    assert "tag: seq_abc123" in config
    assert "name: transgene GFP" in config
    # the sequence itself is embedded in the config in fasta format (yaml block scalar)
    accession = "A0A" + "ABC123".ljust(6, "0") + "1"
    assert "    sequence: |" in config
    assert f"      >tr|{accession}|TRANSGENE_GFP transgene GFP OS=unassigned OX=0 SV=1" in config
    assert "      MVSKGEEELSKGIEEF" in config
    # uniprot format style header with a fake uniprot accession derived from the tag
    accession = "A0A" + "ABC123".ljust(6, "0") + "1"
    assert fasta.startswith(f">tr|{accession}|TRANSGENE_GFP transgene GFP OS=unassigned OX=0 SV=1\n")
    assert "MVSKGEEELSKGIEEF" in fasta


def test_sample_list_matches_samples_page_download(archive_bytes):
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        sample_list = archive.read("sub-1/01_samples/00_metadata/sample_list.txt").decode("utf-8")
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


def test_settings_accept_default_folder_structure():
    settings = SubmissionArchive()
    assert "00_study" in settings.folder_structure


def test_settings_reject_missing_required_folder():
    with pytest.raises(ValueError, match="00_study"):
        SubmissionArchive(folder_structure={
            "01_samples": {"00_metadata": None, "01_preparation": None},
            "03_processed": None,
        })


def test_settings_reject_missing_required_subfolder():
    with pytest.raises(ValueError, match="01_samples/00_metadata"):
        SubmissionArchive(folder_structure={
            "00_study": None,
            "01_samples": {"01_preparation": None},
            "03_processed": None,
        })


def test_settings_accept_custom_structure_with_required_folders():
    settings = SubmissionArchive(folder_structure={
        "00_study": {"reports": None},
        "01_samples": {"00_metadata": {"lists": None}, "01_preparation": None},
        "03_processed": None,
        "99_extra": None,
    })
    assert settings.required_folders == ["00_study", "01_samples/00_metadata", "03_processed"]
