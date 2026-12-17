import pandas as pd

from setup_utils.reactome_import import (
    REACTOME_PATHWAY_ID_PATTERN,
    annotation_description,
    build_pathway_frame,
    build_pathway_id_map,
    parse_uniprot2reactome,
)


def test_reactome_pathway_id_pattern():
    assert REACTOME_PATHWAY_ID_PATTERN.match("R-HSA-70171")
    assert REACTOME_PATHWAY_ID_PATTERN.match("R-DME-72163")
    assert not REACTOME_PATHWAY_ID_PATTERN.match("HSA-70171")
    assert not REACTOME_PATHWAY_ID_PATTERN.match("map00010")
    assert not REACTOME_PATHWAY_ID_PATTERN.match("WP100")


def test_parse_uniprot2reactome():
    text = (
        "P04406\tR-HSA-70171\thttps://reactome.org/PathwayBrowser/#/R-HSA-70171\tGlycolysis\tREACT_1234\tHomo sapiens\n"
        "P00533\tR-HSA-70171\thttps://reactome.org/PathwayBrowser/#/R-HSA-70171\tGlycolysis\tREACT_1234\tHomo sapiens\n"
        "P04406\tR-HSA-177929\thttps://reactome.org/PathwayBrowser/#/R-HSA-177929\tGlyceraldehyde-3-phosphate bypass\tREACT_1234\tHomo sapiens\n"
        "P06151\tR-MMU-70171\thttps://reactome.org/PathwayBrowser/#/R-MMU-70171\tGlycolysis\tREACT_1234\tMus musculus\n"
        "\n"
        "bad-row\tR-HSA-70171\n"
        "P04406\tHSA-70171\thttps://reactome.org/PathwayBrowser/#/HSA-70171\tGlycolysis\tREACT_1234\tHomo sapiens\n"
    )
    pathways_by_species = parse_uniprot2reactome(text)
    assert set(pathways_by_species) == {"Homo sapiens", "Mus musculus"}
    assert pathways_by_species["Homo sapiens"] == {
        "R-HSA-70171": ("Glycolysis", ["P00533", "P04406"]),
        "R-HSA-177929": ("Glyceraldehyde-3-phosphate bypass", ["P04406"]),
    }
    assert pathways_by_species["Mus musculus"] == {
        "R-MMU-70171": ("Glycolysis", ["P06151"]),
    }


def test_build_pathway_frame():
    pathways = {
        "R-HSA-70171": ("Glycolysis", ["P04406", "P00533"]),
        "R-HSA-8875169": ("No proteins", []),
    }
    df = build_pathway_frame(pathways)
    expected = pd.DataFrame(
        {
            "Reactome": ["R-HSA-70171", "R-HSA-70171"],
            "Pathway": ["Glycolysis", "Glycolysis"],
            "UniProt": ["P04406", "P00533"],
        },
        columns=["Reactome", "Pathway", "UniProt"],
    )
    pd.testing.assert_frame_equal(df, expected)


def test_build_pathway_id_map_pools_species_ids():
    human = pd.DataFrame(
        {
            "Reactome": ["R-HSA-70171", "R-HSA-70171"],
            "Pathway": ["Glycolysis", "Glycolysis"],
            "UniProt": ["P00533", "P04406"],
        },
        columns=["Reactome", "Pathway", "UniProt"],
    )
    mouse = pd.DataFrame(
        {
            "Reactome": ["R-MMU-70171"],
            "Pathway": ["Glycolysis"],
            "UniProt": ["P06151"],
        },
        columns=["Reactome", "Pathway", "UniProt"],
    )
    id_map = build_pathway_id_map({"UP000005640": human, "UP000002311": mouse, "UP00000414": None})
    assert id_map == {"Glycolysis": ["R-HSA-70171", "R-MMU-70171"]}
    assert build_pathway_id_map({}) == {}


def test_annotation_description_lists_all_ids():
    description = annotation_description(["R-HSA-70171", "R-MMU-70171"], "Glycolysis")
    assert description == "Reactome pathway Glycolysis (R-HSA-70171, R-MMU-70171)"
