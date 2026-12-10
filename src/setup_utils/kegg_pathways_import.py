"""
Download KEGG pathways for UniProt proteomes and insert them as annotation
groups.

For every UniProt reference proteome in the database (e.g. UP000005640) the
script resolves the matching KEGG organism code (e.g. hsa), downloads the
organism's pathway list, the gene->pathway links and the gene->UniProt
conversion from the KEGG REST API, and writes one TSV per proteome into
``<resources_path>/annotations/KEGG/<proteome_tag>/``. Each pathway becomes an
annotation of an annotation group named ``KEGG Pathways (<species>)``; the
protein tags are the UniProt accessions (the Protein tags in the database),
filtered to the proteins present in the respective proteome.

The generated config JSON is compatible with
``Annotations._utils_insert_from_file`` so the insertion reuses the same
machinery as the MitoCarta import (deterministic annotation group tags via
``create_hierarchical_hash``). Note that, like the MitoCarta import, re-running
the insert adds a fresh set of annotation nodes under the same group.

Usage (from the src directory):

    python -m setup_utils.kegg_pathways_import \
        --resources_path ../resources --user_tag <lead-user-tag>

Defaults to all UniProt reference proteomes present in the database; restrict
with ``--proteome_tags`` (UniProt proteome ids) or ``--organisms`` (KEGG
organism codes). ``--download_only`` only fetches and writes the resource
files, ``--insert_only`` inserts previously downloaded files without
downloading again.
"""
import argparse
import json
import os
import re
import sys
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

import pandas as pd

from services.annotations.uniprot import _get_with_retries

KEGG_REST_URL = "https://rest.kegg.jp"
UNIPROT_SEARCH_URL = "https://rest.uniprot.org/uniprotkb/search"
UNIPROT_PROTEOME_TAG_PATTERN = re.compile(r"^UP\d{6,9}$")
KEGG_SOURCE = "KEGG"
KEGG_ANNOTATION_GROUP_URL = "https://www.genome.jp/kegg/pathway.html"
PATHWAY_DIGITS_PATTERN = re.compile(r"(\d{5})$")


def fetch_text(path: str) -> str:
    """Fetches a KEGG REST endpoint and returns the plain text response.

    Parameters
    ----------
    path : str
        The endpoint path, e.g. ``/list/pathway/hsa``.

    Returns
    -------
    str
        The response body as text.
    """
    response = _get_with_retries(KEGG_REST_URL + path)
    response.raise_for_status()
    return response.text


def parse_pathway_list(text: str, organism: str) -> Dict[str, str]:
    """Parses the KEGG ``list/pathway/<organism>`` response.

    Rows look like ``hsa00010\\tGlycolysis / Gluconeogenesis - Homo sapiens
    (human)``; the organism suffix is stripped from the pathway name.

    Parameters
    ----------
    text : str
        The plain text response.
    organism : str
        The KEGG organism code (e.g. ``hsa``).

    Returns
    -------
    Dict[str, str]
        Mapping of pathway ids (e.g. ``hsa00010``) to pathway names.
    """
    pathways: Dict[str, str] = {}
    for line in text.strip().splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        pathway_id = parts[0].strip()
        if not pathway_id.startswith(organism):
            continue
        name = parts[1].strip()
        if " - " in name:
            name = name.rsplit(" - ", 1)[0].strip()
        if name:
            pathways[pathway_id] = name
    return pathways


def parse_reference_pathway_list(text: str) -> Dict[str, str]:
    """Parses the KEGG ``list/pathway`` response (reference pathway maps).

    Rows look like ``map00010\tGlycolysis / Gluconeogenesis``. Used as a
    fallback name source for pathway ids that are missing from the
    organism-specific pathway list.

    Parameters
    ----------
    text : str
        The plain text response.

    Returns
    -------
    Dict[str, str]
        Mapping of reference pathway ids (e.g. ``map00010``) to pathway
        names.
    """
    pathways: Dict[str, str] = {}
    for line in text.strip().splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        pathway_id = parts[0].strip()
        match = PATHWAY_DIGITS_PATTERN.search(pathway_id)
        if pathway_id.startswith("map") and match is not None:
            pathways[pathway_id] = parts[1].strip()
    return pathways


def parse_pathway_gene_links(text: str, organism: str) -> List[Tuple[str, str]]:
    """Parses the KEGG ``link/pathway/<organism>`` response.

    Rows look like ``hsa:10327\\tpath:hsa00010``.

    Parameters
    ----------
    text : str
        The plain text response.
    organism : str
        The KEGG organism code (e.g. ``hsa``).

    Returns
    -------
    List[Tuple[str, str]]
        Tuples of KEGG gene ids (e.g. ``hsa:10327``) and pathway ids
        (e.g. ``hsa00010``).
    """
    links: List[Tuple[str, str]] = []
    gene_prefix = organism + ":"
    pathway_prefix = "path:" + organism
    for line in text.strip().splitlines():
        parts = line.split("\t")
        if len(parts) != 2:
            continue
        gene = parts[0].strip()
        pathway = parts[1].strip()
        if not gene.startswith(gene_prefix) or not pathway.startswith(pathway_prefix):
            continue
        links.append((gene, pathway[len("path:"):]))
    return links


def parse_uniprot_conversion(text: str, organism: str) -> Dict[str, List[str]]:
    """Parses the KEGG ``conv/uniprot/<organism>`` response.

    Rows look like ``hsa:1\\tup:P04217``.

    Parameters
    ----------
    text : str
        The plain text response.
    organism : str
        The KEGG organism code (e.g. ``hsa``).

    Returns
    -------
    Dict[str, List[str]]
        Mapping of KEGG gene ids (e.g. ``hsa:1``) to UniProt accessions.
    """
    mapping: Dict[str, List[str]] = defaultdict(list)
    gene_prefix = organism + ":"
    for line in text.strip().splitlines():
        parts = line.split("\t")
        if len(parts) != 2:
            continue
        left = parts[0].strip()
        right = parts[1].strip()
        if left.startswith("up:") and right.startswith(gene_prefix):
            left, right = right, left
        if right.startswith("up:") and left.startswith(gene_prefix):
            mapping[left].append(right[len("up:"):])
    return dict(mapping)


def is_metabolic_pathway(pathway_id: str) -> bool:
    """Checks whether a KEGG pathway id belongs to the metabolism category.

    Metabolic pathway ids map to the numeric range 00010-01399 (e.g.
    ``hsa00010`` Glycolysis); non-metabolic categories start at 01500 (drug
    resistance) / 02000 (global and overview maps of cellular processes).

    Parameters
    ----------
    pathway_id : str
        The KEGG pathway id, e.g. ``hsa00010``.

    Returns
    -------
    bool
        True if the pathway is a metabolic pathway.
    """
    match = PATHWAY_DIGITS_PATTERN.search(pathway_id)
    if match is None:
        return False
    return 10 <= int(match.group(1)) <= 1399


def build_pathway_frame(
    pathways: Dict[str, str],
    links: List[Tuple[str, str]],
    kegg_to_uniprot: Dict[str, List[str]],
    metabolism_only: bool = True,
    reference_pathways: Optional[Dict[str, str]] = None,
) -> pd.DataFrame:
    """Builds the pathway annotation table from the parsed KEGG responses.

    Parameters
    ----------
    pathways : Dict[str, str]
        Pathway id to pathway name mapping (from ``parse_pathway_list``).
    links : List[Tuple[str, str]]
        Gene to pathway links (from ``parse_pathway_gene_links``).
    kegg_to_uniprot : Dict[str, List[str]]
        KEGG gene id to UniProt accessions mapping (from
        ``parse_uniprot_conversion``).
    metabolism_only : bool, optional
        Whether to keep only metabolic pathways, by default True.
    reference_pathways : Optional[Dict[str, str]], optional
        Reference pathway id to name mapping (from
        ``parse_reference_pathway_list``) used as a fallback for pathway ids
        that are missing from the organism-specific pathway list.

    Returns
    -------
    pd.DataFrame
        Table with the columns ``Pathway`` and ``UniProt`` with one row per
        (pathway, protein) pair. Pathways without a resolvable name are
        skipped so that annotations always carry the real pathway name.
    """
    pathway_to_uniprots: Dict[str, set] = defaultdict(set)
    for gene, pathway_id in links:
        if metabolism_only and not is_metabolic_pathway(pathway_id):
            continue
        pathway_to_uniprots[pathway_id].update(kegg_to_uniprot.get(gene, []))
    rows = []
    for pathway_id in sorted(pathway_to_uniprots):
        name = pathways.get(pathway_id)
        if name is None and reference_pathways is not None:
            match = PATHWAY_DIGITS_PATTERN.search(pathway_id)
            if match is not None:
                name = reference_pathways.get("map" + match.group(1))
        if name is None:
            continue
        for uniprot in sorted(pathway_to_uniprots[pathway_id]):
            rows.append({"Pathway": name, "UniProt": uniprot})
    return pd.DataFrame(rows, columns=["Pathway", "UniProt"])


def download_pathway_frame(organism: str, metabolism_only: bool = True) -> pd.DataFrame:
    """Downloads all KEGG data for an organism and builds the annotation table.

    Parameters
    ----------
    organism : str
        The KEGG organism code, e.g. ``hsa``.
    metabolism_only : bool, optional
        Whether to keep only metabolic pathways, by default True.

    Returns
    -------
    pd.DataFrame
        Table with the columns ``Pathway`` and ``UniProt``.
    """
    pathways = parse_pathway_list(fetch_text(f"/list/pathway/{organism}"), organism)
    links = parse_pathway_gene_links(fetch_text(f"/link/pathway/{organism}"), organism)
    kegg_to_uniprot = parse_uniprot_conversion(fetch_text(f"/conv/uniprot/{organism}"), organism)
    reference_pathways = None
    if any(pathway_id not in pathways for _, pathway_id in links):
        reference_pathways = parse_reference_pathway_list(fetch_text("/list/pathway"))
    return build_pathway_frame(
        pathways,
        links,
        kegg_to_uniprot,
        metabolism_only=metabolism_only,
        reference_pathways=reference_pathways,
    )


def resolve_kegg_organism(proteome_tag: str) -> Optional[str]:
    """Resolves a UniProt proteome tag to the KEGG organism code.

    Queries the UniProt REST API for entries of the proteome and reads the
    KEGG cross-reference (e.g. ``hsa:10357``) of the first entry that has one.

    Parameters
    ----------
    proteome_tag : str
        The UniProt proteome tag, e.g. ``UP000005640``.

    Returns
    -------
    Optional[str]
        The KEGG organism code (e.g. ``hsa``) or None if the proteome has no
        KEGG cross-references.
    """
    params = {
        "query": f"(proteome:{proteome_tag})",
        "fields": "accession,xref_kegg",
        "format": "tsv",
        "size": 500,
    }
    response = _get_with_retries(UNIPROT_SEARCH_URL, params=params)
    response.raise_for_status()
    lines = response.text.strip().splitlines()
    for line in lines[1:]:
        parts = line.split("\t")
        for value in parts[1:]:
            for token in value.split(";"):
                token = token.strip()
                if ":" not in token or token.startswith("up:"):
                    continue
                organism = token.split(":")[0]
                if organism and not organism.isdigit():
                    return organism
    return None


def parse_genome_organism_list(text: str) -> Dict[str, str]:
    """Parses the KEGG ``list/genome`` response.

    Rows look like ``T01001\thsa; Homo sapiens (human)``.

    Parameters
    ----------
    text : str
        The plain text response.

    Returns
    -------
    Dict[str, str]
        Mapping of KEGG organism codes (e.g. ``hsa``) to species names
        (e.g. ``Homo sapiens (human)``).
    """
    organisms: Dict[str, str] = {}
    for line in text.strip().splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        entry = parts[1].strip()
        if "; " not in entry:
            continue
        code, name = entry.split("; ", 1)
        code = code.strip()
        name = name.strip()
        if code and name:
            organisms[code] = name
    return organisms


def list_organisms() -> Dict[str, str]:
    """Lists all KEGG organisms.

    Uses the ``list/genome`` endpoint. The ``list/organism`` endpoint is
    documented by KEGG but rejected with HTTP 400 for some clients, so it is
    not used.

    Returns
    -------
    Dict[str, str]
        Mapping of KEGG organism codes (e.g. ``hsa``) to species names
        (e.g. ``Homo sapiens (human)``).
    """
    return parse_genome_organism_list(fetch_text("/list/genome"))


def write_resources(df: pd.DataFrame, proteome_tag: str, species_name: str, kegg_folder: str) -> str:
    """Writes the pathway TSV and the annotation group config for a proteome.

    Parameters
    ----------
    df : pd.DataFrame
        The pathway annotation table (columns ``Pathway`` and ``UniProt``).
    proteome_tag : str
        The UniProt proteome tag, e.g. ``UP000005640``.
    species_name : str
        The species name used in the annotation group text.
    kegg_folder : str
        Path to the KEGG resources folder
        (``<resources_path>/annotations/KEGG``).

    Returns
    -------
    str
        The path of the written config JSON, ready for
        ``Annotations._utils_insert_from_file``.
    """
    folder = os.path.join(kegg_folder, proteome_tag)
    os.makedirs(folder, exist_ok=True)
    df.to_csv(os.path.join(folder, "pathways.tsv"), sep="\t", index=False)
    config = {
        "groups": [
            {
                "annotation_group": {
                    "text": f"KEGG Pathways ({species_name})",
                    "description": f"KEGG pathway annotations for {species_name} "
                                    f"(UniProt proteome {proteome_tag}).",
                    "source": KEGG_SOURCE,
                    "url": KEGG_ANNOTATION_GROUP_URL,
                },
                "annotations": [
                    {
                        "file_path": os.path.join(proteome_tag, "pathways.tsv"),
                        "annotation_text_column": "Pathway",
                        "protein_tag_column": "UniProt",
                    }
                ],
            }
        ]
    }
    config_path = os.path.join(folder, "kegg_pathways.json")
    with open(config_path, "w", encoding="utf-8") as file:
        json.dump(config, file, indent=2)
    return config_path


def filter_to_proteome(df: pd.DataFrame, db, proteome_tag: str) -> pd.DataFrame:
    """Filters the pathway table to the proteins present in a proteome.

    Parameters
    ----------
    df : pd.DataFrame
        The pathway annotation table (columns ``Pathway`` and ``UniProt``).
    db
        The database facade.
    proteome_tag : str
        The UniProt proteome tag.

    Returns
    -------
    pd.DataFrame
        The filtered table.
    """
    protein_tags = set(db.proteins.get_protein_tags_by_proteome(proteome_tag))
    if not protein_tags:
        return df.iloc[0:0]
    return df[df["UniProt"].isin(protein_tags)]


def run(
    proteome_tags: Optional[List[str]] = None,
    organisms: Optional[List[str]] = None,
    resources_path: str = os.path.join("resources"),
    user_tag: Optional[str] = None,
    metabolism_only: bool = True,
    download: bool = True,
    insert: bool = True,
    db=None,
) -> None:
    """Downloads KEGG pathways and inserts them as annotation groups.

    Parameters
    ----------
    proteome_tags : Optional[List[str]]
        UniProt proteome tags to process. Defaults to all UniProt reference
        proteomes in the database.
    organisms : Optional[List[str]]
        KEGG organism codes to restrict to. Proteomes that resolve to another
        organism are skipped.
    resources_path : str, optional
        Path to the resources folder, by default ``resources``.
    user_tag : Optional[str]
        The user tag attributed to the annotation groups. Defaults to the
        lead user.
    metabolism_only : bool, optional
        Whether to keep only metabolic pathways, by default True.
    download : bool, optional
        Whether to download the KEGG data, by default True.
    insert : bool, optional
        Whether to insert the annotation groups into the database, by
        default True.
    db
        An existing database facade. A new connection is created when omitted.
    """
    if not download and not insert:
        print("Nothing to do: both download and insert are disabled.")
        return
    if insert and db is None:
        from lib.database.Database import Database
        db = Database.DB()
    if proteome_tags is None or user_tag is None:
        if db is None:
            from lib.database.Database import Database
            db = Database.DB()
        if proteome_tags is None:
            proteome_tags = [
                tag for tag in db.proteomes.find()
                if UNIPROT_PROTEOME_TAG_PATTERN.match(tag or "")
            ]
        if user_tag is None:
            user_tag = db.users.get_lead_user()
            if user_tag is None:
                raise ValueError("No lead user found in the database. Provide --user_tag.")
    organisms = set(organisms) if organisms else None
    kegg_folder = os.path.join(resources_path, "annotations", "KEGG")
    try:
        kegg_organisms = list_organisms()
    except Exception as e:
        print(f"Could not fetch the KEGG organism list ({e}); using organism codes as species names.")
        kegg_organisms = {}
    failed_proteome_tags = []
    for proteome_tag in proteome_tags:
        try:
            _run_for_proteome(
                proteome_tag=proteome_tag,
                kegg_folder=kegg_folder,
                kegg_organisms=kegg_organisms,
                organisms=organisms,
                metabolism_only=metabolism_only,
                download=download,
                insert=insert,
                db=db,
                user_tag=user_tag,
            )
        except Exception as e:
            failed_proteome_tags.append(proteome_tag)
            print(f"Error while processing {proteome_tag}: {e}")
    if failed_proteome_tags:
        print(f"Finished with errors for proteome(s): {', '.join(failed_proteome_tags)}")


def _run_for_proteome(
    proteome_tag: str,
    kegg_folder: str,
    kegg_organisms: Dict[str, str],
    organisms: Optional[set],
    metabolism_only: bool,
    download: bool,
    insert: bool,
    db,
    user_tag: Optional[str],
) -> None:
    """Downloads and/or inserts the KEGG pathway annotations for one proteome.

    Parameters
    ----------
    proteome_tag : str
        The UniProt proteome tag.
    kegg_folder : str
        Path to the KEGG resources folder.
    kegg_organisms : Dict[str, str]
        Mapping of KEGG organism codes to species names.
    organisms : Optional[set]
        KEGG organism codes to restrict to, if any.
    metabolism_only : bool
        Whether to keep only metabolic pathways.
    download : bool
        Whether to download the KEGG data.
    insert : bool
        Whether to insert the annotation groups into the database.
    db
        The database facade.
    user_tag : Optional[str]
        The user tag attributed to the annotation groups.
    """
    proteome_folder = os.path.join(kegg_folder, proteome_tag)
    config_path = os.path.join(proteome_folder, "kegg_pathways.json")
    if download:
        organism = resolve_kegg_organism(proteome_tag)
        if organism is None:
            print(f"Skipping {proteome_tag}: no KEGG cross-references in UniProt.")
            return
        if organisms is not None and organism not in organisms:
            print(f"Skipping {proteome_tag}: KEGG organism '{organism}' not selected.")
            return
        print(f"Downloading KEGG pathways for {proteome_tag} ({organism})...")
        df = download_pathway_frame(organism, metabolism_only=metabolism_only)
        if insert:
            df = filter_to_proteome(df, db, proteome_tag)
        if df.empty:
            print(f"Skipping {proteome_tag}: no pathway proteins found.")
            return
        species_name = kegg_organisms.get(organism, organism)
        os.makedirs(proteome_folder, exist_ok=True)
        config_path = write_resources(df, proteome_tag, species_name, kegg_folder)
        print(f"  {len(df)} rows, {df['Pathway'].nunique()} pathways -> {config_path}")
    if insert:
        if not os.path.exists(config_path):
            print(f"Skipping {proteome_tag}: {config_path} not found. Run without --insert_only first.")
            return
        db.annotations._utils_insert_from_file(
            file_path=config_path,
            folder_path=kegg_folder,
            user_tag=user_tag,
        )
        print(f"  Inserted annotation group for {proteome_tag}.")


def main(argv: Optional[List[str]] = None) -> None:
    """Command-line entry point.

    Parameters
    ----------
    argv : Optional[List[str]]
        The command-line arguments. Defaults to ``sys.argv[1:]``.
    """
    parser = argparse.ArgumentParser(
        description="Download KEGG pathways and insert them as annotation groups."
    )
    parser.add_argument("--proteome_tags", default=None,
                        help="Comma-separated UniProt proteome ids, e.g. UP000005640,UP000002311. "
                             "Defaults to all UniProt reference proteomes in the database.")
    parser.add_argument("--organisms", default=None,
                        help="Comma-separated KEGG organism codes to restrict to, e.g. hsa,mmu.")
    parser.add_argument("--resources_path", default="resources",
                        help="Path to the resources folder.")
    parser.add_argument("--user_tag", default=None,
                        help="User tag attributed to the annotation groups. Defaults to the lead user.")
    parser.add_argument("--all_pathways", action="store_true",
                        help="Import all KEGG pathways instead of only metabolic ones.")
    parser.add_argument("--download_only", action="store_true",
                        help="Only download and write the resource files.")
    parser.add_argument("--insert_only", action="store_true",
                        help="Only insert previously downloaded resource files.")
    args = parser.parse_args(argv)
    proteome_tags = args.proteome_tags.split(",") if args.proteome_tags else None
    organisms = args.organisms.split(",") if args.organisms else None
    run(
        proteome_tags=proteome_tags,
        organisms=organisms,
        resources_path=args.resources_path,
        user_tag=args.user_tag,
        metabolism_only=not args.all_pathways,
        download=not args.insert_only,
        insert=not args.download_only,
    )


if __name__ == "__main__":
    main()
