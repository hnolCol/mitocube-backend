"""
Download Reactome pathways for UniProt proteomes and insert them as
annotation groups.

Reactome publishes a flat, one-line-per-link mapping
``https://reactome.org/download/current/UniProt2Reactome.txt`` with the
columns UniProt accession, Reactome pathway id (e.g. ``R-HSA-70171``),
pathway url, pathway name, evidence code and species name (e.g. ``Homo
sapiens``), so no id conversion is needed. The file pools the pathways of
all species and is downloaded once per run.

For every UniProt reference proteome in the database (e.g. UP000005640) the
script resolves the species name via the UniProt REST API (e.g. ``Homo
sapiens``), extracts that species' pathways from the mapping and writes one
TSV per proteome into
``<resources_path>/annotations/Reactome/<proteome_tag>/``.

All species pool into a single annotation group ``Reactome Pathways`` with
one annotation per pathway name (e.g. ``Glycolysis``), keyed by the pathway
name within the group; the annotation protein links are the UniProt
accessions (the Protein tags in the database), filtered to the proteins
present in the respective proteome. Because the species-specific pathway
ids (``R-HSA-70171`` and ``R-MMU-70171``) are curated instances of the
same pathway, the annotations pool the proteins of all species and the
description lists all pathway ids sharing the name; proteome specificity
is resolved by the database layer (only known proteins are linked) and by
the analysis views (only proteins quantified in a submission are shown).
Insertion is an upsert via ``Annotations.merge_annotation``: refreshing a
proteome replaces that proteome's protein links and preserves the links of
other proteomes, and re-running does not duplicate annotations.

The import is atomic with respect to downloads: the download phase runs
for all selected proteomes first and any download or resolution error
aborts the run before anything is written to the database, so a failed
download leaves the database unchanged. Proteomes whose species has no
Reactome coverage or no proteome proteins are skipped benignly and do not
block the update of the other proteomes.

Usage (from the src directory):

    python -m setup_utils.reactome_import \
        --resources_path ../resources --user_tag <lead-user-tag>

Defaults to all UniProt reference proteomes present in the database; restrict
with ``--proteome_tags`` (UniProt proteome ids) or ``--species`` (scientific
species names, e.g. ``Homo sapiens``). ``--download_only`` only fetches and
writes the resource files, ``--insert_only`` inserts previously downloaded
files without downloading again.
"""
import argparse
import os
import re
from typing import Dict, List, Optional, Tuple

import pandas as pd

from config.models.annotations.annotations import AnnotationGroupsModel, AnnotationsModel
from services.annotations.uniprot import _get_with_retries
from services.encryption import create_hierarchical_hash
from setup_utils.kegg_pathways_import import (
    UNIPROT_PROTEOME_TAG_PATTERN,
    filter_to_proteome,
)

REACTOME_DOWNLOAD_URL = "https://reactome.org/download/current/UniProt2Reactome.txt"
REACTOME_ANNOTATION_GROUP_TEXT = "Reactome Pathways"
REACTOME_SOURCE = "Reactome"
REACTOME_ANNOTATION_GROUP_URL = "https://reactome.org"
REACTOME_PATHWAY_ID_PATTERN = re.compile(r"^R-[A-Z0-9]+-\d+$")
UNIPROT_SEARCH_URL = "https://rest.uniprot.org/uniprotkb/search"


def parse_uniprot2reactome(text: str) -> Dict[str, Dict[str, Tuple[str, List[str]]]]:
    """Parses the UniProt2Reactome.txt mapping.

    Rows look like ``P04406\\tR-HSA-70171\\thttps://reactome.org/...\\tGlycolysis\\tREACTOME\\tHomo sapiens``:
    UniProt accession, Reactome pathway id, pathway url, pathway name,
    evidence code and species name.

    Parameters
    ----------
    text : str
        The plain text response of ``UniProt2Reactome.txt``.

    Returns
    -------
    Dict[str, Dict[str, Tuple[str, List[str]]]]
        Mapping of species names to mappings of pathway ids to (pathway name,
        sorted unique UniProt accessions) tuples. Malformed rows and rows
        without a Reactome pathway id are skipped.
    """
    pathways_by_species: Dict[str, Dict[str, Tuple[str, List[str]]]] = {}
    for line in text.strip().splitlines():
        parts = line.split("\t")
        if len(parts) < 6:
            continue
        uniprot = parts[0].strip()
        pathway_id = parts[1].strip()
        name = parts[3].strip()
        species = parts[5].strip()
        if not uniprot or not name or not species:
            continue
        if REACTOME_PATHWAY_ID_PATTERN.match(pathway_id) is None:
            continue
        known_name, uniprots = pathways_by_species.setdefault(
            species, {}
        ).get(pathway_id, (name, []))
        pathways_by_species[species][pathway_id] = (
            known_name,
            sorted(set(uniprots) | {uniprot}),
        )
    return pathways_by_species


def build_pathway_frame(
    pathways: Dict[str, Tuple[str, List[str]]],
) -> pd.DataFrame:
    """Builds the pathway annotation table of one species.

    Parameters
    ----------
    pathways : Dict[str, Tuple[str, List[str]]]
        Mapping of pathway ids to (pathway name, UniProt accessions), as
        returned by ``parse_uniprot2reactome`` for one species.

    Returns
    -------
    pd.DataFrame
        Table with the columns ``Reactome`` (the pathway id, e.g.
        ``R-HSA-70171``), ``Pathway`` (the pathway name) and ``UniProt``
        with one row per (pathway, protein) pair. Pathways without UniProt
        accessions are skipped.
    """
    rows = []
    for pathway_id in sorted(pathways):
        name, uniprots = pathways[pathway_id]
        if not uniprots:
            continue
        for uniprot in uniprots:
            rows.append({"Reactome": pathway_id, "Pathway": name, "UniProt": uniprot})
    return pd.DataFrame(rows, columns=["Reactome", "Pathway", "UniProt"])


def download_pathway_frames() -> Dict[str, pd.DataFrame]:
    """Downloads the UniProt2Reactome mapping and builds the per species
    pathway annotation tables.

    Returns
    -------
    Dict[str, pd.DataFrame]
        Mapping of species names to tables with the columns ``Reactome``,
        ``Pathway`` and ``UniProt`` (see ``build_pathway_frame``).
    """
    response = _get_with_retries(REACTOME_DOWNLOAD_URL)
    response.raise_for_status()
    pathways_by_species = parse_uniprot2reactome(response.text)
    return {
        species: build_pathway_frame(pathways)
        for species, pathways in pathways_by_species.items()
    }


def resolve_species_name(proteome_tag: str) -> Optional[str]:
    """Resolves a UniProt proteome tag to the scientific species name.

    Queries the UniProt REST API for entries of the proteome and reads the
    organism name (e.g. ``Homo sapiens (Human)``) of the first entry; the
    scientific part before the parenthetical common name is returned so it
    matches the species names of the Reactome mapping.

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


def write_resources(df: pd.DataFrame, proteome_tag: str, reactome_folder: str) -> str:
    """Writes the pathway TSV for a proteome.

    Parameters
    ----------
    df : pd.DataFrame
        The pathway annotation table (columns ``Reactome``, ``Pathway`` and
        ``UniProt``).
    proteome_tag : str
        The UniProt proteome tag, e.g. ``UP000005640``.
    reactome_folder : str
        Path to the Reactome resources folder
        (``<resources_path>/annotations/Reactome``).

    Returns
    -------
    str
        The path of the written TSV, ready for ``read_resources``.
    """
    folder = os.path.join(reactome_folder, proteome_tag)
    os.makedirs(folder, exist_ok=True)
    tsv_path = os.path.join(folder, "pathways.tsv")
    df.to_csv(tsv_path, sep="\t", index=False)
    return tsv_path


def read_resources(proteome_tag: str, reactome_folder: str) -> pd.DataFrame:
    """Reads the pathway TSV of a proteome written by ``write_resources``.

    Parameters
    ----------
    proteome_tag : str
        The UniProt proteome tag, e.g. ``UP000005640``.
    reactome_folder : str
        Path to the Reactome resources folder
        (``<resources_path>/annotations/Reactome``).

    Returns
    -------
    pd.DataFrame
        The pathway annotation table (columns ``Reactome``, ``Pathway`` and
        ``UniProt``).
    """
    tsv_path = os.path.join(reactome_folder, proteome_tag, "pathways.tsv")
    return pd.read_csv(tsv_path, sep="\t")


def build_pathway_id_map(pathway_frames: Dict[str, pd.DataFrame]) -> Dict[str, List[str]]:
    """Maps pathway names to all Reactome pathway ids using that name.

    The same curated pathway has species-specific ids (``R-HSA-70171`` and
    ``R-MMU-70171`` are both ``Glycolysis``) whose proteins pool into one
    annotation; the description lists all ids so it is stable regardless of
    which proteome is refreshed.

    Parameters
    ----------
    pathway_frames : Dict[str, pd.DataFrame]
        Mapping of species names (or proteome tags in insert-only mode) to
        pathway annotation tables with the columns ``Reactome`` and
        ``Pathway``.

    Returns
    -------
    Dict[str, List[str]]
        Mapping of pathway names to sorted unique Reactome pathway ids.
    """
    ids_by_name: Dict[str, set] = {}
    for frame in pathway_frames.values():
        if frame is None or len(frame) == 0:
            continue
        for name, group in frame.groupby("Pathway"):
            ids_by_name.setdefault(name, set()).update(group["Reactome"])
    return {name: sorted(ids) for name, ids in ids_by_name.items()}


def annotation_description(pathway_ids: List[str], name: str) -> str:
    """Builds the annotation description of a Reactome pathway.

    Parameters
    ----------
    pathway_ids : List[str]
        All Reactome pathway ids sharing the pathway name, e.g.
        ``["R-HSA-70171", "R-MMU-70171"]``.
    name : str
        The pathway name.

    Returns
    -------
    str
        The description including the Reactome pathway ids.
    """
    return f"Reactome pathway {name} ({', '.join(pathway_ids)})"


def merge_annotation_group(db, user_tag: str) -> str:
    """Creates the pooled Reactome pathway annotation group if needed.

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
        "text": REACTOME_ANNOTATION_GROUP_TEXT,
        "description": "Pathway annotations from Reactome, pooled across species.",
        "source": REACTOME_SOURCE,
        "url": REACTOME_ANNOTATION_GROUP_URL,
    }
    group_tag = create_hierarchical_hash(group)
    db.annotation_groups.insert(
        annotationgroup=AnnotationGroupsModel(tag=group_tag, **group),
        user_tag=user_tag,
    )
    return group_tag


def merge_pathway_annotations(
    df: pd.DataFrame,
    db,
    group_tag: str,
    proteome_tag: str,
    pathway_id_map: Dict[str, List[str]],
) -> int:
    """Upserts the pathway annotations of one proteome into the pooled group.

    Each pathway becomes one annotation (matched by text within the group).
    The protein links of the given proteome are replaced; protein links of
    other proteomes are preserved.

    Parameters
    ----------
    df : pd.DataFrame
        The pathway annotation table (columns ``Reactome``, ``Pathway`` and
        ``UniProt``).
    db
        The database facade.
    group_tag : str
        The annotation group tag.
    proteome_tag : str
        The UniProt proteome tag whose protein links are refreshed.
    pathway_id_map : Dict[str, List[str]]
        Mapping of pathway names to all Reactome pathway ids sharing the
        name (from ``build_pathway_id_map``) used for the stable annotation
        description.

    Returns
    -------
    int
        The number of annotations upserted.
    """
    n_annotations = 0
    for (pathway_id, name), group in df.groupby(["Reactome", "Pathway"], sort=True):
        annotation = AnnotationsModel(
            text=name,
            description=annotation_description(pathway_id_map.get(name, [pathway_id]), name),
            source=REACTOME_SOURCE,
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
    """Downloads Reactome pathways and inserts them as annotation groups.

    The download phase runs for all selected proteomes first; a download or
    species resolution error aborts the run before anything is written to the
    database, so a failed download leaves the database unchanged. Proteomes
    whose species has no Reactome coverage or no proteome proteins are
    skipped benignly and do not block the other proteomes.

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
        Whether to download the Reactome data, by default True.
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
    reactome_folder = os.path.join(resources_path, "annotations", "Reactome")

    frames: Dict[str, Optional[pd.DataFrame]] = {}
    if download:
        try:
            print("Downloading the Reactome UniProt2Reactome mapping (this can take a few minutes)...")
            pathway_frames = download_pathway_frames()
            print(f"  {len(pathway_frames)} species with pathway protein links.")
        except Exception as e:
            print(f"Downloading the Reactome pathway mapping failed ({e}); the database is left unchanged.")
            return
        failed_proteome_tags = []
        for proteome_tag in proteome_tags:
            try:
                species_name = resolve_species_name(proteome_tag)
                if species_name is None:
                    print(f"Skipping {proteome_tag}: no entries found in UniProt.")
                    continue
                if species is not None and species_name not in species:
                    print(f"Skipping {proteome_tag}: species '{species_name}' not selected.")
                    continue
                frame = pathway_frames.get(species_name)
                if frame is None:
                    print(f"Skipping {proteome_tag}: no Reactome pathways found for {species_name}.")
                    continue
                print(f"Downloading Reactome pathways for {proteome_tag} ({species_name})...")
                if insert:
                    frame = filter_to_proteome(frame, db, proteome_tag)
                if frame.empty:
                    print(f"Skipping {proteome_tag}: no pathway proteins found.")
                    continue
                tsv_path = write_resources(frame, proteome_tag, reactome_folder)
                print(f"  {len(frame)} rows, {frame['Pathway'].nunique()} pathways -> {tsv_path}")
                frames[proteome_tag] = frame
            except Exception as e:
                failed_proteome_tags.append(proteome_tag)
                print(f"Error while downloading the Reactome pathways for {proteome_tag}: {e}")
        if failed_proteome_tags:
            print(
                f"Reactome pathway download failed for proteome(s) {', '.join(failed_proteome_tags)}; "
                "the database is left unchanged. Run again once the download works for all selected proteomes."
            )
            return
        if insert:
            insertable_tags = [tag for tag in proteome_tags if tag in frames]
        else:
            insertable_tags = []
    else:
        insertable_tags = [
            tag for tag in proteome_tags
            if os.path.exists(os.path.join(reactome_folder, tag, "pathways.tsv"))
        ]
        missing_tags = [tag for tag in proteome_tags if tag not in insertable_tags]
        if missing_tags:
            print(f"Skipping proteome(s) without downloaded resources: {', '.join(missing_tags)}.")
        frames = {tag: read_resources(tag, reactome_folder) for tag in insertable_tags}

    if not insert:
        return
    pathway_id_map = build_pathway_id_map(frames)
    group_tag = merge_annotation_group(db=db, user_tag=user_tag)
    print(f"Annotation group '{REACTOME_ANNOTATION_GROUP_TEXT}' ({group_tag}) ready.")
    for proteome_tag in insertable_tags:
        frame = frames[proteome_tag]
        if frame is None:
            continue
        n_annotations = merge_pathway_annotations(
            df=frame,
            db=db,
            group_tag=group_tag,
            proteome_tag=proteome_tag,
            pathway_id_map=pathway_id_map,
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
        description="Download Reactome pathways and insert them as annotation groups."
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
