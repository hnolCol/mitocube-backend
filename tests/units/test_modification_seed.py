import json
from pathlib import Path

from config.models.modifications import ModificationInsertModel

RESOURCES = Path(__file__).resolve().parents[2] / "resources"
MODIFICATIONS_FILE = RESOURCES / "modifications" / "modifications.json"
ATTRIBUTES_FILE = RESOURCES / "attributes" / "attributes.json"


def test_default_modifications_seed_is_valid():
    data = json.loads(MODIFICATIONS_FILE.read_text())
    attribute_tag = data["attribute_tag"]
    assert attribute_tag.startswith("att_")
    models = [ModificationInsertModel(attribute_tag=attribute_tag, **entry) for entry in data["modifications"]]
    assert len(models) >= 10
    assert len({model.unimod_id for model in models}) == len(models), "UniMod ids in the seed must be unique"
    assert len({model.tag for model in models}) == len(models), "Modification tags in the seed must be unique"
    for model in models:
        assert model.tag == f"{attribute_tag}:{model.value}"
        assert model.mass_shift != 0.0
        assert all(len(aa) == 1 for aa in model.amino_acids)


def test_peptide_modification_attribute_seeded_and_gated_by_ptm_enrichment():
    attributes = json.loads(ATTRIBUTES_FILE.read_text())["attributes"]
    by_tag = {attribute["tag"]: attribute for attribute in attributes}
    modification_attribute = by_tag["att_peptide_modification"]
    required_traits = modification_attribute["requires"].split("|")
    assert required_traits, "att_peptide_modification must be gated by the PTM enrichment traits"

    traits = json.loads(ATTRIBUTES_FILE.read_text())["traits"]
    trait_tags = {trait["tag"] for trait in traits}
    for required_trait in required_traits:
        assert required_trait in trait_tags, f"The gating trait {required_trait} must exist in the seed"

    # the default modifications reference the seeded attribute
    modifications = json.loads(MODIFICATIONS_FILE.read_text())
    assert modifications["attribute_tag"] == "att_peptide_modification"
