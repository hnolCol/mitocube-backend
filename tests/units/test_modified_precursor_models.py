import pytest
from pydantic import ValidationError

from config.models.precursors import (
    PrecursorInsertModel,
    PrecursorModificationSiteModel,
    derive_precursor_tag,
    parse_modification_strings,
)
from config.models.submissions.quantifications import PrecursorQuantificationModel


def test_parse_modification_string():
    site = PrecursorModificationSiteModel.from_string("s4:21")
    assert site.residue == "S"
    assert site.position == 4
    assert site.unimod_id == 21
    assert site.to_string() == "S4:21"


@pytest.mark.parametrize("bad", ["", "S4", "S:21", "S0:21", "S4:0", "S4:phospho", "ST4:21"])
def test_parse_modification_string_rejects_invalid(bad):
    with pytest.raises(ValueError):
        PrecursorModificationSiteModel.from_string(bad)


def test_derive_precursor_tag_unmodified():
    assert derive_precursor_tag("PEPTIDEK", 2) == "PEPTIDEK.2"


def test_derive_precursor_tag_modified_sorted_and_deduplicated():
    sites = parse_modification_strings(["T8:21", "S4:21", "s4:21"])
    assert derive_precursor_tag("PEPTIDEK", 2, sites) == "PEPTIDEK.2_S4:21_T8:21"


def test_precursor_insert_model_derives_and_checks_tag():
    precursor = PrecursorInsertModel(
        tag="PEPTIDEK.2_T4:21",
        sequence="PEPTIDEK",
        charge=2,
        protein_group_tags=["pg1"],
        modifications=["t4:21"],
    )
    assert precursor.tag == "PEPTIDEK.2_T4:21"
    assert precursor.modifications == ["T4:21"]


def test_precursor_insert_model_rejects_wrong_tag():
    with pytest.raises(ValidationError, match="does not match the derived tag"):
        PrecursorInsertModel(
            tag="PEPTIDEK.2",
            sequence="PEPTIDEK",
            charge=2,
            protein_group_tags=["pg1"],
            modifications=["T4:21"],
        )


def test_precursor_insert_model_rejects_residue_mismatch():
    with pytest.raises(ValidationError, match="does not match the sequence residue"):
        PrecursorInsertModel(
            tag="PEPTIDEK.2_S4:21",
            sequence="PEPTIDEK",
            charge=2,
            protein_group_tags=["pg1"],
            modifications=["S4:21"],  # position 4 in PEPTIDEK is T, not S
        )


def test_precursor_insert_model_rejects_position_outside_sequence():
    with pytest.raises(ValidationError, match="outside the sequence"):
        PrecursorInsertModel(
            tag="PEPTIDEK.2_T99:21",
            sequence="PEPTIDEK",
            charge=2,
            protein_group_tags=["pg1"],
            modifications=["T99:21"],
        )


def test_precursor_quantification_model_requires_tag_without_modifications():
    with pytest.raises(ValidationError, match="tag is required"):
        PrecursorQuantificationModel(sample_tag="s1", value=22.0)


def test_precursor_quantification_model_derives_tag_for_modified_row():
    quant = PrecursorQuantificationModel(
        sample_tag="s1",
        value=22.0,
        sequence="PEPTIDEK",
        charge=2,
        modifications=["T4:21"],
    )
    assert quant.tag == "PEPTIDEK.2_T4:21"


def test_precursor_quantification_model_requires_sequence_and_charge_for_modified_row():
    with pytest.raises(ValidationError, match="sequence and the charge"):
        PrecursorQuantificationModel(sample_tag="s1", value=22.0, modifications=["T4:21"])


def test_precursor_quantification_model_rejects_tag_mismatch():
    with pytest.raises(ValidationError, match="does not match the derived tag"):
        PrecursorQuantificationModel(
            tag="PEPTIDEK.2",
            sample_tag="s1",
            value=22.0,
            sequence="PEPTIDEK",
            charge=2,
            modifications=["T4:21"],
        )
