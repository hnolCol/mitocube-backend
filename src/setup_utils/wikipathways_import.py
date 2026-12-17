"""
Download WikiPathways pathways for UniProt proteomes and insert them as
annotation groups.

WikiPathways publishes an RDF dump per release
(``https://data.wikipathways.org/current/rdf/wikipathways-<date>-rdf-wp.zip``)
with one Turtle file per pathway. Every file carries the pathway title
(``dc:title``), the species (``wp:organismName``) and the UniProt bridge
references of its data nodes (``wp:bdbUniprot``), so no id conversion is
needed. The current release's zip name is resolved from the release
directory listing because it contains the release date.

For every UniProt reference proteome in the database (e.g. UP000005640) the
script resolves the species name via the UniProt REST API (e.g. ``Homo
sapiens``), extracts that species' pathways from the RDF dump and writes one
TSV per proteome into
``<resources_path>/annotations/WikiPathways/<proteome_tag>/``.

All species pool into a single annotation group ``WikiPathways`` with one
annotation per pathway (e.g. ``WP100`` Glutathione metabolism), keyed by the
pathway id; the annotation protein links are the UniProt accessions (the
Protein tags in the database), filtered to the proteins present in the
respective proteome. Pathway ids are shared between species (the human and
mouse apoptosis pathways are distinct WP ids, but the annotations pool the
proteins of all species); proteome specificity is resolved by the database
layer (only known proteins are linked) and by the analysis views (only
proteins quantified in a submission are shown). Insertion is an upsert via
``Annotations.merge_annotation``: refreshing a proteome replaces that
proteome's protein links and preserves the links of other proteomes, and
re-running does not duplicate annotations.

Usage (from the src directory):

    python -m setup_utils.wikipathways_import \
        --resources_path ../resources --user_tag <lead-user-tag>

Defaults to all UniProt reference proteomes present in the database; restrict
with ``--proteome_tags`` (UniProt proteome ids) or ``--species`` (scientific
species names, e.g. ``Homo sapiens``). ``--download_only`` only fetches and
writes the resource files, ``--insert_only`` inserts previously downloaded
files without downloading again.
"""
import argparse
import io
import os
import re
import sys
import zipfile
from typing import Dict, List, Optional, Tuple

import pandas as pd

from config.models.annotations.annotations import AnnotationGroupsModel, AnnotationsModel
from services.annotations.uniprot import _get_with_retries
from services.encryption import create_hierarchical_hash
from setup_utils.kegg_pathways_import import (
    UNIPROT_PROTEOME_TAG_PATTERN,
    filter_to_proteome,
)

WIKIPATHWAYS_DATA_URL = "https://data.wikipathways.org"
WIKIPATHWAYS_RDF_LISTING_URL = WIKIPATHWAYS_DATA_URL + "/current/rdf/"
UNIPROT_SEARCH_URL = "https://rest.uniprot.org/uniprotkb/search"
WIKIPATHWAYS_ANNOTATION_GROUP_TEXT = "WikiPathways"
WIKIPATHWAYS_SOURCE = "WikiPathways"
WIKIPATHWAYS_ANNOTATION_GROUP_URL = "https://www.wikipathways.org"
RDF_WP_ZIP_NAME_PATTERN = re.compile(r"wikipathways-(\d{8})-rdf-wp\.zip")
WP_ID_PATTERN = re.compile(r"identifiers\.org/wikipathways/(WP\d+)")
ORGANISM_NAME_PATTERN = re.compile(r'wp:organismName\s+"((?:[^"\\]|\\.)*)"')
TITLE_PATTERN = re.compile(r'dc:title\s+"((?:[^"\\]|\\.)*)"')
UNIPROT_XREF_PATTERN = re.compile(r"wp:bdbUniprot\s+((?:<[^>]+>\s*,\s*)*<[^>]+>)")
UNIPROT_ACC_PATTERN = re.compile(r"identifiers\.org/uniprot/([A-Za-z0-9_-]+)")


def fetch_current_rdf_zip_name(listing_text: str) -> Optional[str]:
    """Finds the current rdf-wp zip name in the release directory listing.

    Parameters
    ----------
    listing_text : str
        The HTML body of ``https://data.wikipathways.org/current/rdf/``.

    Returns
    -------
    Optional[str]
        The zip file name, e.g. ``wikipathways-20261210-rdf-wp.zip``, or None
        if the listing does not contain it.
    """
    match = RDF_WP_ZIP_NAME_PATTERN.search(listing_text)
    if match is None:
        return None
    return match.group(0)


def unescape_turtle_string(value: str) -> str:
    """Unescapes a double-quoted Turtle string literal.

    Parameters
    ----------
    value : str
        The string between the quotes of a Turtle literal, e.g. ``Apoptosis
        modulation by HSP70``.

    Returns
    -------
    str
        The unescaped string.
    """
    return (
        value.replace('\\"', '"')
        .replace("\\n", "\n")
        .replace("\\t", "\t")
        .replace("\\\\", "\\")
    )


def parse_pathway_ttl(text: str) -> Optional[Tuple[str, str, str, List[str]]]:
    """Parses one WikiPathways rdf-wp Turtle file.

    Every file describes one pathway revision: the pathway id and title, the
    species and the UniProt bridge references of the data nodes.

    Parameters
    ----------
    text : str
        The Turtle file content.

    Returns
    -------
    Optional[Tuple[str, str, str, List[str]]]
        Tuple of pathway id (e.g. ``WP166``), pathway title, species name
        (e.g. ``Mus musculus``) and sorted unique UniProt accessions, or None
        if the file does not carry a pathway id, title or species.
    """
    id_match = WP_ID_PATTERN.search(text)
    title_match = TITLE_PATTERN.search(text)
    organism_match = ORGANISM_NAME_PATTERN.search(text)
    if id_match is None or title_match is None or organism_match is None:
        return None
    uniprots = set()
    for xref_match in UNIPROT_XREF_PATTERN.finditer(text):
        for accession in UNIPROT_ACC_PATTERN.findall(xref_match.group(1)):
            uniprots.add(accession)
    return (
        id_match.group(1),
        unescape_turtle_string(title_match.group(1)),
        unescape_turtle_string(organism_match.group(1)),
        sorted(uniprots),
    )


def parse_rdf_zip(zip_content: bytes) -> Dict[str, Dict[str, Tuple[str, List[str]]]]:
    """Parses all pathway Turtle files of the rdf-wp zip.

    Parameters
    ----------
    zip_content : bytes
        The zip file content of ``wikipathways-<date>-rdf-wp.zip``.

    Returns
    -------
    Dict[str, Dict[str, Tuple[str, List[str]]]]
        Mapping of species names to mappings of pathway ids to (title,
        UniProt accessions) tuples.
    """
    pathways_by_species: Dict[str, Dict[str, Tuple[str, List[str]]]] = {}
    with zipfile.ZipFile(io.BytesIO(zip_content)) as archive:
        for name in archive.namelist():
            if not name.endswith(".ttl"):
                continue
            try:
                text = archive.read(name).decode("utf-8")
            except (UnicodeDecodeError, KeyError):
                continue
            parsed = parse_pathway_ttl(text)
            if parsed is None:
                continue
            wp_id, title, species, uniprots = parsed
            species_pathways = pathways_by_species.setdefault(species, {})
            known_title, known_uniprots = species_pathways.get(wp_id, (title, []))
            species_pathways[wp_id] = (known_title, sorted(set(known_uniprots) | set(uniprots)))
    return pathways_by_species


def download_pathway_frames() -> Dict[str, pd.DataFrame]:
    """Downloads the current WikiPathways rdf-wp dump and builds the per
    species pathway annotation tables.

    Returns
    -------
    Dict[str, pd.DataFrame]
        Mapping of species names to tables with the columns
        ``WikiPathways`` (the pathway id, e.g. ``WP100``), ``Pathway`` (the
        pathway title) and ``UniProt`` with one row per (pathway, protein)
        pair. Pathways without UniProt accessions are skipped.
    """
    listing = _get_with_retries(WIKIPATHWAYS_RDF_LISTING_URL)
    listing.raise_for_status()
    zip_name = fetch_current_rdf_zip_name(listing.text)
    if zip_name is None:
        raise ValueError(
            f"Could not find the rdf-wp zip in the WikiPathways listing at {WIKIPATHWAYS_RDF_LISTING_URL}."
        )
    response = _get_with_retries(WIKIPATHWAYS_RDF_LISTING_URL + zip_name)
    response.raise_for_status()
    pathways_by_species = parse_rdf_zip(response.content)
    frames: Dict[str, pd.DataFrame] = {}
    for species, pathways in pathways_by_species.items():
        rows = []
        for wp_id in sorted(pathways):
            title, uniprots = pathways[wp_id]
            if not uniprots:
                continue
            for uniprot in uniprots:
                rows.append({"WikiPathways": wp_id, "Pathway": title, "UniProt": uniprot})
        if rows:
            frames[species] = pd.DataFrame(rows, columns=["WikiPathways", "Pathway", "UniProt"])
    return frames


def resolve_species_name(proteome_tag: str) -> Optional[str]:
    """Resolves a UniProt proteome tag to the scientific species name.

    Queries the UniProt REST API for entries of the proteome and reads the
    organism name (e.g. ``Homo sapiens (Human)``) of the first entry; the
    scientific part before the parenthetical common name is returned so it
    matches the ``wp:organismName`` values of the WikiPathways dump.

    Parameters
    ----------
    proteome_tag : str
        The UniProt proteome tag, e.g. ``UP000005640``.

    Returns
    -------
    Optional[str]
        The scientific species name (e.g. ``Homo sapiens``) or None if the
        proteome has no entries.
    """
    params = {
        "query": f"(proteome:{proteome_tag})",
        "fields": "accession,organism_name",
        "format": "tsv",
        "size": 1,
    }
    response = _get_with_retries(UNIPROT_SEARCH_URL, params=params)
    response.raise_for_status()
    lines = response.text.strip().splitlines()
    for line in lines[1:]:
        parts = line.split("\t")
        for value in parts[1:]:
            value = value.strip()
            if not value:
                continue
            return value.split(" (")[0].strip()
    return None


def write_resources(df: pd.DataFrame, proteome_tag: str, wikipathways_folder: str) -> str:
    """Writes the pathway TSV for a proteome.

    Parameters
    ----------
    df : pd.DataFrame
        The pathway annotation table (columns ``WikiPathways``, ``Pathway``
        and ``UniProt``).
    proteome_tag : str
        The UniProt proteome tag, e.g. ``UP000005640``.
    wikipathways_folder : str
        Path to the WikiPathways resources folder
        (``<resources_path>/annotations/WikiPathways``).

    Returns
    -------
    str
        The path of the written TSV, ready for ``read_resources``.
    """
    folder = os.path.join(wikipathways_folder, proteome_tag)
    os.makedirs(folder, exist_ok=True)
    tsv_path = os.path.join(folder, "pathways.tsv")
    df.to_csv(tsv_path, sep="\t", index=False)
    return tsv_path


def read_resources(proteome_tag: str, wikipathways_folder: str) -> pd.DataFrame:
    """Reads the pathway TSV of a proteome written by ``write_resources``.

    Parameters
    ----------
    proteome_tag : str
        The UniProt proteome tag, e.g. ``UP000005640``.
    wikipathways_folder : str
        Path to the WikiPathways resources folder
        (``<resources_path>/annotations/WikiPathways``).

    Returns
    -------
    pd.DataFrame
        The pathway annotation table (columns ``WikiPathways``, ``Pathway``
        and ``UniProt``).
    """
    tsv_path = os.path.join(wikipathways_folder, proteome_tag, "pathways.tsv")
    return pd.read_csv(tsv_path, sep="\t")


def annotation_description(wp_id: str, name: str) -> str:
    """Builds the annotation description of a WikiPathways pathway.

    Parameters
    ----------
    wp_id : str
        The WikiPathways pathway id, e.g. ``WP100``.
    name : str
        The pathway title.

    Returns
    -------
    str
        The description including the WikiPathways pathway id.
    """
    return f"WikiPathways pathway {name} ({wp_id})"


def merge_annotation_group(db, user_tag: str) -> str:
    """Creates the pooled WikiPathways annotation group if needed.

    The group is shared by all species; pathway annotations are matched by
    text within the group and pool the proteins of all species. Proteome
    specificity is resolved by the database layer, which only links proteins
    that exist and by the analysis views, which only show proteins quantified
    in the respective submission.

    Parameters
    ----------
    db
        The database facade.
    user_tag : str
        The user tag attributed to the annotation group.

    Returns
    -------
    str
        The annotation group tag.
    """
    group = {
        "text": WIKIPATHWAYS_ANNOTATION_GROUP_TEXT,
        "description": "Pathway annotations from WikiPathways, pooled across species.",
        "source": WIKIPATHWAYS_SOURCE,
        "url": WIKIPATHWAYS_ANNOTATION_GROUP_URL,
    }
    group_tag = create_hierarchical_hash(group)
    db.annotation_groups.insert(
        annotationgroup=AnnotationGroupsModel(tag=group_tag, **group),
        user_tag=user_tag,
    )
    return group_tag


def merge_pathway_annotations(df: pd.DataFrame, db, group_tag: str, proteome_tag: str) -> int:
    """Upserts the pathway annotations of one proteome into the pooled group.

    Each pathway becomes one annotation (matched by text within the group).
    The protein links of the given proteome are replaced; protein links of
    other proteomes are preserved.

    Parameters
    ----------
    df : pd.DataFrame
        The pathway annotation table (columns ``WikiPathways``, ``Pathway``
        and ``UniProt``).
    db
        The database facade.
    group_tag : str
        The annotation group tag.
    proteome_tag : str
        The UniProt proteome tag whose protein links are refreshed.

    Returns
    -------
    int
        The number of annotations upserted.
    """
    n_annotations = 0
    for (wp_id, name), group in df.groupby(["WikiPathways", "Pathway"], sort=True):
        annotation = AnnotationsModel(
            text=name,
            description=annotation_description(wp_id, name),
            source=WIKIPATHWAYS_SOURCE,
            protein_tags=sorted(set(group["UniProt"])),
            group_tag=group_tag,
        )
        db.annotations.merge_annotation(annotation=annotation, proteome_tag=proteome_tag)
        n_annotations += 1
    return n_annotations


def run(
    proteome_tags: Optional[List[str]] = None,
    species: Optional[List[str]] = None,
    resources_path: str = os.path.join("resources"),
    user_tag: Optional[str] = None,
    download: bool = True,
    insert: bool = True,
    db=None,
) -> None:
    """Downloads WikiPathways pathways and inserts them as annotation groups.

    Parameters
    ----------
    proteome_tags : Optional[List[str]]
        UniProt proteome tags to process. Defaults to all UniProt reference
        proteomes in the database.
    species : Optional[List[str]]
        Scientific species names to restrict to (e.g. ``Homo sapiens``).
        Proteomes that resolve to another species are skipped.
    resources_path : str, optional
        Path to the resources folder, by default ``resources``.
    user_tag : Optional[str]
        The user tag attributed to the annotation groups. Defaults to the
        lead user.
    download : bool, optional
        Whether to download the WikiPathways data, by default True.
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
    species = set(species) if species else None
    wikipathways_folder = os.path.join(resources_path, "annotations", "WikiPathways")
    group_tag = None
    if insert:
        group_tag = merge_annotation_group(db=db, user_tag=user_tag)
        print(f"Annotation group '{WIKIPATHWAYS_ANNOTATION_GROUP_TEXT}' ({group_tag}) ready.")
    pathway_frames: Dict[str, pd.DataFrame] = {}
    if download:
        print("Downloading the WikiPathways pathway dump (this can take a few minutes)...")
        pathway_frames = download_pathway_frames()
        print(f"  {len(pathway_frames)} species with pathway protein links.")
    failed_proteome_tags = []
    for proteome_tag in proteome_tags:
        try:
            _run_for_proteome(
                proteome_tag=proteome_tag,
                wikipathways_folder=wikipathways_folder,
                pathway_frames=pathway_frames,
                species=species,
                download=download,
                insert=insert,
                db=db,
                user_tag=user_tag,
                group_tag=group_tag,
            )
        except Exception as e:
            failed_proteome_tags.append(proteome_tag)
            print(f"Error while processing {proteome_tag}: {e}")
    if failed_proteome_tags:
        print(f"Finished with errors for proteome(s): {', '.join(failed_proteome_tags)}")


def _run_for_proteome(
    proteome_tag: str,
    wikipathways_folder: str,
    pathway_frames: Dict[str, pd.DataFrame],
    species: Optional[set],
    download: bool,
    insert: bool,
    db,
    user_tag: Optional[str],
    group_tag: Optional[str],
) -> None:
    """Downloads and/or upserts the WikiPathways pathway annotations for one
    proteome into the pooled annotation group.

    Parameters
    ----------
    proteome_tag : str
        The UniProt proteome tag.
    wikipathways_folder : str
        Path to the WikiPathways resources folder.
    pathway_frames : Dict[str, pd.DataFrame]
        Mapping of species names to pathway annotation tables (only needed
        when downloading).
    species : Optional[set]
        Scientific species names to restrict to, if any.
    download : bool
        Whether to download the WikiPathways data.
    insert : bool
        Whether to upsert the annotations into the database.
    db
        The database facade.
    user_tag : Optional[str]
        The user tag attributed to the annotation group.
    group_tag : Optional[str]
        The pooled annotation group tag.
    """
    proteome_folder = os.path.join(wikipathways_folder, proteome_tag)
    tsv_path = os.path.join(proteome_folder, "pathways.tsv")
    if download:
        species_name = resolve_species_name(proteome_tag)
        if species_name is None:
            print(f"Skipping {proteome_tag}: no entries found in UniProt.")
            return
        if species is not None and species_name not in species:
            print(f"Skipping {proteome_tag}: species '{species_name}' not selected.")
            return
        df = pathway_frames.get(species_name)
        if df is None:
            print(f"Skipping {proteome_tag}: no WikiPathways pathways found for {species_name}.")
            return
        print(f"Downloading WikiPathways pathways for {proteome_tag} ({species_name})...")
        if insert:
            df = filter_to_proteome(df, db, proteome_tag)
        if df.empty:
            print(f"Skipping {proteome_tag}: no pathway proteins found.")
            return
        os.makedirs(proteome_folder, exist_ok=True)
        tsv_path = write_resources(df, proteome_tag, wikipathways_folder)
        print(f"  {len(df)} rows, {df['Pathway'].nunique()} pathways -> {tsv_path}")
    if insert:
        if not os.path.exists(tsv_path):
            print(f"Skipping {proteome_tag}: {tsv_path} not found. Run without --insert_only first.")
            return
        df = read_resources(proteome_tag, wikipathways_folder)
        n_annotations = merge_pathway_annotations(
            df=df,
            db=db,
            group_tag=group_tag,
            proteome_tag=proteome_tag,
        )
        print(f"  Upserted {n_annotations} pathway annotations for {proteome_tag}.")


def main(argv: Optional[List[str]] = None) -> None:
    """Command-line entry point.

    Parameters
    ----------
    argv : Optional[List[str]]
        The command-line arguments. Defaults to ``sys.argv[1:]``.
    """
    parser = argparse.ArgumentParser(
        description="Download WikiPathways pathways and insert them as annotation groups."
    )
    parser.add_argument("--proteome_tags", default=None,
                        help="Comma-separated UniProt proteome ids, e.g. UP000005640,UP000002311. "
                             "Defaults to all UniProt reference proteomes in the database.")
    parser.add_argument("--species", default=None,
                        help="Comma-separated scientific species names to restrict to, "
                             "e.g. 'Homo sapiens,Mus musculus'.")
    parser.add_argument("--resources_path", default="resources",
                        help="Path to the resources folder.")
    parser.add_argument("--user_tag", default=None,
                        help="User tag attributed to the annotation groups. Defaults to the lead user.")
    parser.add_argument("--download_only", action="store_true",
                        help="Only download and write the resource files.")
    parser.add_argument("--insert_only", action="store_true",
                        help="Only insert previously downloaded resource files.")
    args = parser.parse_args(argv)
    proteome_tags = args.proteome_tags.split(",") if args.proteome_tags else None
    species = args.species.split(",") if args.species else None
    run(
        proteome_tags=proteome_tags,
        species=species,
        resources_path=args.resources_path,
        user_tag=args.user_tag,
        download=not args.insert_only,
        insert=not args.download_only,
    )


if __name__ == "__main__":
    main()
