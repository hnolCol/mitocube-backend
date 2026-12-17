import pandas as pd

from setup_utils.wikipathways_import import (
    fetch_current_rdf_zip_name,
    parse_pathway_ttl,
    parse_rdf_zip,
    unescape_turtle_string,
)


def test_fetch_current_rdf_zip_name():
    listing = (
        "<html><body>Index of /current/rdf/</body>\n"
        '<a href="wikipathways-20261210-rdf-gpml.zip">gpml</a>\n'
        '<a href="wikipathways-20261210-rdf-wp.zip">wp</a>\n'
        '<a href="wikipathways-20261211-rdf-authors.zip">authors</a>\n'
        "</html>"
    )
    assert fetch_current_rdf_zip_name(listing) == "wikipathways-20261210-rdf-wp.zip"
    assert fetch_current_rdf_zip_name("<html>no zip here</html>") is None


def test_unescape_turtle_string():
    assert unescape_turtle_string("Apoptosis modulation by HSP70") == "Apoptosis modulation by HSP70"
    assert unescape_turtle_string('TGF\\u03b2 signaling") pathway') == 'TGF\\u03b2 signaling") pathway'
    assert unescape_turtle_string("line\\nbreak") == "line\nbreak"


def _ttl(wp_id="WP166", title="Apoptosis modulation by HSP70", organism="Mus musculus"):
    header = (
        "@prefix wp:      <http://vocabularies.wikipathways.org/wp#> .\n"
        "@prefix dc:      <http://purl.org/dc/elements/1.1/> .\n"
        "\n"
    )
    node = (
        "<http://rdf.wikipathways.org/Pathway/" + wp_id + "_r141788/DataNode/b86>\n"
        "        rdf:type             wp:DataNode ;\n"
        '        rdfs:label          "Nfkb1" ;\n'
        "        dcterms:isPartOf    <https://identifiers.org/wikipathways/" + wp_id + "_r141788> ;\n"
        '        wp:bdbUniprot       <https://identifiers.org/uniprot/V9GX90> , <https://identifiers.org/uniprot/P25799> ;\n'
        "        wp:isAbout          <http://rdf.wikipathways.org/Pathway/" + wp_id + "_r141788/DataNode/f6f6e> .\n"
        "\n"
    )
    pathway = (
        "<https://identifiers.org/wikipathways/" + wp_id + "_r141788>\n"
        "        rdf:type               wp:Pathway ;\n"
        '        dc:title               "' + title + '"@en ;\n'
        '        wp:organismName        "' + organism + '" ;\n'
        "        wp:wpIdentifier        \"" + wp_id + "\" .\n"
    )
    return header + node + pathway


def test_parse_pathway_ttl():
    parsed = parse_pathway_ttl(_ttl())
    assert parsed == ("WP166", "Apoptosis modulation by HSP70", "Mus musculus", ["P25799", "V9GX90"])


def test_parse_pathway_ttl_multiple_nodes_deduplicates():
    text = _ttl()
    text += (
        "<http://rdf.wikipathways.org/Pathway/WP166_r141788/DataNode/c91>\n"
        "        rdf:type             wp:DataNode ;\n"
        '        rdfs:label          "Bid" ;\n'
        "        dcterms:isPartOf    <https://identifiers.org/wikipathways/WP166_r141788> ;\n"
        '        wp:bdbUniprot       <https://identifiers.org/uniprot/P70444> , <https://identifiers.org/uniprot/P25799> ;\n'
        "        wp:isAbout          <http://rdf.wikipathways.org/Pathway/WP166_r141788/DataNode/f6f6f> .\n"
    )
    parsed = parse_pathway_ttl(text)
    assert parsed[3] == ["P25799", "P70444", "V9GX90"]


def test_parse_pathway_ttl_incomplete_returns_none():
    assert parse_pathway_ttl("no pathway here") is None
    text = _ttl().replace('        dc:title               "Apoptosis modulation by HSP70"@en ;\n', "")
    assert parse_pathway_ttl(text) is None


def test_parse_pathway_ttl_without_uniprots():
    text = _ttl(wp_id="WP1", title="Empty", organism="Homo sapiens")
    text = text.replace(
        '        wp:bdbUniprot       <https://identifiers.org/uniprot/V9GX90> , <https://identifiers.org/uniprot/P25799> ;\n',
        "        wp:bdbEnsembl       <https://identifiers.org/ensembl/ENSG00000123374> ;\n",
    )
    parsed = parse_pathway_ttl(text)
    assert parsed == ("WP1", "Empty", "Homo sapiens", [])


def test_parse_rdf_zip(tmp_path):
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("wp/WP166.ttl", _ttl())
        archive.writestr("wp/WP100.ttl", _ttl(wp_id="WP100", title="Glutathione metabolism", organism="Homo sapiens"))
        archive.writestr("wp/not-a-pathway.ttl", "ignored")
        archive.writestr("wp/empty.txt", "")
    pathways_by_species = parse_rdf_zip(buffer.getvalue())
    assert set(pathways_by_species) == {"Mus musculus", "Homo sapiens"}
    assert pathways_by_species["Mus musculus"]["WP166"] == (
        "Apoptosis modulation by HSP70", ["P25799", "V9GX90"]
    )
    assert pathways_by_species["Homo sapiens"]["WP100"] == ("Glutathione metabolism", ["P25799", "V9GX90"])


def test_parse_rdf_zip_pools_revisions():
    import io
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("wp/WP166_r1.ttl", _ttl())
        archive.writestr("wp/WP166_r2.ttl", _ttl())
    pathways_by_species = parse_rdf_zip(buffer.getvalue())
    assert set(pathways_by_species["Mus musculus"]) == {"WP166"}
