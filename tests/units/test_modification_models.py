import pytest
from config.models.modifications import ModificationBaseModel, ModificationInsertModel, ModificationResponseModel
from pydantic import ValidationError


def test_modification_insert_generates_tag_and_search_string():
    modification = ModificationInsertModel(
        attribute_tag="att_peptide_modification",
        value="Phosphorylation",
        text="Phosphorylation",
        description="Phospho modification",
        unimod_id=21,
        mass_shift=79.966331,
        amino_acids=["s", "T", "y"],
    )
    assert modification.tag == "att_peptide_modification:phosphorylation"
    assert modification.amino_acids == ["S", "T", "Y"]
    assert modification.s == "phosphorylation phospho modification unimod:21 s t y"


def test_modification_search_string_is_lowercased():
    modification = ModificationBaseModel(
        attribute_tag="att_peptide_modification",
        value="phosphorylation",
        text="Phosphorylation",
        unimod_id=21,
        mass_shift=79.966331,
        s=["Phosphorylation", "PHOSPHO"],
    )
    assert modification.s == "phosphorylation phospho"


@pytest.mark.parametrize(
    "payload, message",
    [
        (
            dict(attribute_tag="peptide_modification", value="phosphorylation", text="Phosphorylation", unimod_id=21, mass_shift=79.966331),
            "must start with 'att_'",
        ),
        (
            dict(attribute_tag="att_peptide_modification", value="phospho:rylation", text="Phosphorylation", unimod_id=21, mass_shift=79.966331),
            "must not contain ':'",
        ),
        (
            dict(attribute_tag="att_peptide_modification", value="phosphorylation", text="Phosphorylation", unimod_id=-1, mass_shift=79.966331),
            "positive integer",
        ),
        (
            dict(attribute_tag="att_peptide_modification", value="phosphorylation", text="Phosphorylation", unimod_id=21, mass_shift=0.0),
            "must not be zero",
        ),
        (
            dict(attribute_tag="att_peptide_modification", value="phosphorylation", text="Phosphorylation", unimod_id=21, mass_shift=79.966331, amino_acids=["ST"]),
            "one-letter codes",
        ),
    ],
)
def test_modification_validation_errors(payload, message):
    with pytest.raises(ValidationError, match=message):
        ModificationInsertModel(**payload)


def test_modification_response_model_requires_tag():
    with pytest.raises(ValidationError, match="tag"):
        ModificationResponseModel(
            attribute_tag="att_peptide_modification",
            value="phosphorylation",
            text="Phosphorylation",
            unimod_id=21,
            mass_shift=79.966331,
        )


def test_modification_prefix_is_lowercased_and_validated():
    modification = ModificationInsertModel(
        attribute_tag="att_peptide_modification",
        value="phospho",
        text="Phospho",
        unimod_id=21,
        prefix="P",
        mass_shift=79.966331,
    )
    assert modification.prefix == "p"
    assert "p" in modification.s

    with pytest.raises(ValidationError, match="alphanumeric"):
        ModificationInsertModel(
            attribute_tag="att_peptide_modification",
            value="phospho",
            text="Phospho",
            unimod_id=21,
            prefix="phospho!",
            mass_shift=79.966331,
        )
