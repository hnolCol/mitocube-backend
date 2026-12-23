from config.models.conditions_applications import ConditionApplicationTreeModel
from services.condition_application import transform_for_ui


def test_transform_for_ui_preserves_nested_shape_and_arguments():
    tree = ConditionApplicationTreeModel(
        trait_tag="root-trait",
        attribute_tag="att_root",
        value="root-value",
        children=[
            ConditionApplicationTreeModel(
                trait_tag="child-trait",
                attribute_tag="att_child",
                value=2,
            )
        ],
    )

    assert transform_for_ui(tree, r=["preserved"], ca_id="ca-1") == {
        "type": "attribute",
        "id": "ca-1",
        "tag": "att_root",
        "children": [
            {
                "type": "trait",
                "tag": "root-trait",
                "value": "root-value",
                "id": "ca-1",
                "children": [
                    {
                        "type": "attribute",
                        "id": "ca-1",
                        "tag": "att_child",
                        "children": [
                            {
                                "type": "trait",
                                "tag": "child-trait",
                                "value": 2,
                                "id": "ca-1",
                                "children": [],
                            }
                        ],
                    }
                ],
            }
        ],
    }


def test_genotype_and_submission_routers_use_shared_transform():
    from routers.genotypes import genotypes
    from routers.submission import ca

    assert genotypes.transform_for_ui is transform_for_ui
    assert ca.transform_for_ui is transform_for_ui
