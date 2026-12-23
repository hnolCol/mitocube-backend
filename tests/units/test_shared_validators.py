import pytest
from pydantic import ValidationError

from config.models.attributes import AttributeModel, AttributeValueModel, TraitModel
from config.models.modifications import ModificationBaseModel
from config.models.precursors import PrecursorModificationSiteModel
from config.models.spareparts import SparepartModel
from config.models.symptoms import SymptomModel


SEARCH_MODELS = [
    (AttributeModel, {"tag": "att_test", "text": "Test", "allow_input": False}),
    (TraitModel, {"tag": "att_test:value", "text": "Value"}),
    (AttributeValueModel, {"tag": "att_test:value", "text": "Value"}),
    (SymptomModel, {"tag": "symptom", "text": "Symptom", "description": "Description", "priority": 1}),
    (
        SparepartModel,
        {
            "tag": "sparepart",
            "text": "Spare part",
            "company": "Company",
            "description": "Description",
            "product_id": "product",
        },
    ),
]


@pytest.mark.parametrize("model_class, payload", SEARCH_MODELS)
@pytest.mark.parametrize(
    "value, expected",
    [
        (None, ""),
        ("Mixed CASE", "Mixed CASE"),
        (["First", None, "SECOND", 3], "first second 3"),
    ],
)
def test_search_validators_preserve_normalization(model_class, payload, value, expected):
    model = model_class(**payload, s=value)

    assert model.s == expected


def modification_payload():
    return {
        "attribute_tag": "att_peptide_modification",
        "value": "phosphorylation",
        "text": "Phosphorylation",
        "mass_shift": 79.966331,
    }


@pytest.mark.parametrize(
    "model_class, payload",
    [
        (PrecursorModificationSiteModel, {"residue": "S", "position": 4}),
        (ModificationBaseModel, modification_payload()),
    ],
)
def test_unimod_validators_preserve_validation(model_class, payload):
    assert model_class(**payload, unimod_id=21).unimod_id == 21

    for invalid_id in (0, -1):
        with pytest.raises(ValidationError, match="The UniMod id must be a positive integer"):
            model_class(**payload, unimod_id=invalid_id)


def test_modification_string_search_behavior_is_unchanged():
    modification = ModificationBaseModel(**modification_payload(), unimod_id=21, s="Mixed CASE")

    assert modification.s == "mixed case"
