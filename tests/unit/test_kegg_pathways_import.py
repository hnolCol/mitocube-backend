import pandas as pd

from setup_utils.kegg_pathways_import import (
    build_pathway_frame,
    is_metabolic_pathway,
    parse_genome_organism_list,
    parse_pathway_gene_links,
    parse_pathway_list,
    parse_reference_pathway_list,
    parse_uniprot_conversion,
)


def test_parse_genome_organism_list():
    text = (
        "T01001\thsa; Homo sapiens (human)\n"
        "T01002\tmmu; Mus musculus (house mouse)\n"
        "T01003\trno; Rattus norvegicus (rat)\n"
        "T00030\tdme; Drosophila melanogaster (fruit fly)\n"
    )
    organisms = parse_genome_organism_list(text)
    assert organisms == {
        "hsa": "Homo sapiens (human)",
        "mmu": "Mus musculus (house mouse)",
        "rno": "Rattus norvegicus (rat)",
        "dme": "Drosophila melanogaster (fruit fly)",
    }


def test_parse_reference_pathway_list():
    text = (
        "map00010\tGlycolysis / Gluconeogenesis\n"
        "map01100\tMetabolic pathways\n"
        "rn00970\tMethane metabolism\n"
    )
    pathways = parse_reference_pathway_list(text)
    assert pathways == {
        "map00010": "Glycolysis / Gluconeogenesis",
        "map01100": "Metabolic pathways",
    }


def test_parse_pathway_list():
    text = (
        "hsa01100\tMetabolic pathways - Homo sapiens (human)\n"
        "hsa00010\tGlycolysis / Gluconeogenesis - Homo sapiens (human)\n"
        "hsa00532\tGlycosaminoglycan biosynthesis - chondroitin sulfate / dermatan sulfate - Homo sapiens (human)\n"
        "\n"
        "map00010\tGlycolysis / Gluconeogenesis\n"
    )
    pathways = parse_pathway_list(text, "hsa")
    assert pathways == {
        "hsa01100": "Metabolic pathways",
        "hsa00010": "Glycolysis / Gluconeogenesis",
        "hsa00532": "Glycosaminoglycan biosynthesis - chondroitin sulfate / dermatan sulfate",
    }


def test_parse_pathway_gene_links():
    text = (
        "hsa:10327\tpath:hsa00010\n"
        "hsa:124\tpath:hsa00010\n"
        "hsa:124\tpath:map00010\n"
        "mmu:124\tpath:mmu00010\n"
    )
    links = parse_pathway_gene_links(text, "hsa")
    assert links == [("hsa:10327", "hsa00010"), ("hsa:124", "hsa00010")]


def test_parse_uniprot_conversion():
    text = (
        "hsa:1\tup:P04217\n"
        "hsa:10\tup:A4Z6T7\n"
        "hsa:10\tup:P11245\n"
        "mmu:1\tup:P0DMP1\n"
    )
    mapping = parse_uniprot_conversion(text, "hsa")
    assert mapping == {"hsa:1": ["P04217"], "hsa:10": ["A4Z6T7", "P11245"]}


def test_is_metabolic_pathway():
    assert is_metabolic_pathway("hsa00010")
    assert is_metabolic_pathway("hsa01100")
    assert is_metabolic_pathway("hsa01320")
    assert not is_metabolic_pathway("hsa01521")
    assert not is_metabolic_pathway("hsa03010")
    assert not is_metabolic_pathway("hsa04151")
    assert not is_metabolic_pathway("hsa05200")


def test_build_pathway_frame():
    pathways = {"hsa00010": "Glycolysis / Gluconeogenesis", "hsa03010": "Ribosome", "hsa00020": "Citrate cycle (TCA cycle)"}
    links = [
        ("hsa:124", "hsa00010"),
        ("hsa:125", "hsa00010"),
        ("hsa:126", "hsa03010"),
        ("hsa:127", "hsa00020"),
        ("hsa:128", "hsa00030"),
    ]
    kegg_to_uniprot = {
        "hsa:124": ["P04217", "A4Z6T7"],
        "hsa:125": ["P00533"],
        "hsa:126": ["P12345"],
        "hsa:127": ["Q99999"],
        "hsa:128": ["Q88888"],
    }
    reference_pathways = {
        "map00010": "Glycolysis / Gluconeogenesis",
        "map00020": "Citrate cycle (TCA cycle)",
    }
    df = build_pathway_frame(
        pathways, links, kegg_to_uniprot, metabolism_only=True,
        reference_pathways=reference_pathways,
    )
    expected = pd.DataFrame(
        {
            "KEGG": ["map00010", "map00010", "map00010", "map00020"],
            "Pathway": [
                "Glycolysis / Gluconeogenesis",
                "Glycolysis / Gluconeogenesis",
                "Glycolysis / Gluconeogenesis",
                "Citrate cycle (TCA cycle)",
            ],
            "UniProt": ["A4Z6T7", "P00533", "P04217", "Q99999"],
        },
        columns=["KEGG", "Pathway", "UniProt"],
    )
    pd.testing.assert_frame_equal(df, expected)

    df_all = build_pathway_frame(pathways, links, kegg_to_uniprot, metabolism_only=False)
    assert df_all["Pathway"].nunique() == 3


def test_build_pathway_frame_prefers_reference_names():
    pathways = {"hsa00010": "Glycolysis / Gluconeogenesis - Homo sapiens (human)"}
    links = [("hsa:124", "hsa00010")]
    kegg_to_uniprot = {"hsa:124": ["P04217"]}
    reference_pathways = {"map00010": "Glycolysis / Gluconeogenesis"}
    df = build_pathway_frame(
        pathways, links, kegg_to_uniprot, metabolism_only=True,
        reference_pathways=reference_pathways,
    )
    assert df.iloc[0]["KEGG"] == "map00010"
    assert df.iloc[0]["Pathway"] == "Glycolysis / Gluconeogenesis"
    assert df.iloc[0]["UniProt"] == "P04217"
