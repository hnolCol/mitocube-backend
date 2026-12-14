import pytest

from lib.database.neo4j.Samples import get_sample_tag


SUBMISSION_TAG = "kXeMa"


@pytest.mark.parametrize(
    "sample_name",
    [
        "20250115_kXeMa_aB3xZ_01",
        "20250115_kXeMa_aB3xZ_10",
        "20250115_kXeMa_01",
        "20250115_kXeMa_aB3xZ_with_underscores",
    ],
)
def test_get_sample_tag_returns_sample_name_when_pattern_matches(sample_name):
    assert get_sample_tag(sample_name, SUBMISSION_TAG) == sample_name


@pytest.mark.parametrize(
    "sample_name",
    [
        "kXeMa_aB3xZ_01",
        "2025-01-15_kXeMa_aB3xZ_01",
        "20250115_otherTag_aB3xZ_01",
        "20250115_kXeMa_",
        "2025015_kXeMa_aB3xZ_01",
        "20250115_kXema_aB3xZ_01",
        "",
    ],
)
def test_get_sample_tag_raises_when_pattern_does_not_match(sample_name):
    with pytest.raises(ValueError):
        get_sample_tag(sample_name, SUBMISSION_TAG)


def test_get_sample_tag_escapes_submission_tag():
    assert get_sample_tag("20250115_a.b+01_x_01", "a.b+01") == "20250115_a.b+01_x_01"
    with pytest.raises(ValueError):
        get_sample_tag("20250115_aXb01_x_01", "a.b+01")
