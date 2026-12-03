"""
Service for building the per-submission archive zip.

The archive contains the configured folder structure below a root folder
named after the submission tag, the README describing the folder layout and
the submission state report at the moment of the download. Markdown
documents are additionally provided as self-contained HTML files.
"""

import html
import io
import re
import zipfile
from datetime import datetime, timezone
from typing import Dict, Optional

from config.settings.submission_archive import get_submission_archive_settings
from services.export_submissions import export_submission_to_markdown


def _escape_inline(text: str) -> str:
    """Escape HTML and convert inline markdown (code, bold, italic)."""
    escaped = html.escape(text)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"(?<!\*)\*([^*\s][^*]*)\*(?!\*)", r"<em>\1</em>", escaped)
    return escaped


def _table_to_html(rows) -> str:
    """Convert markdown table lines to an HTML table."""
    cells = [row.strip().strip("|").split("|") for row in rows]
    header = [c.strip() for c in cells[0]]
    body = [[c.strip() for c in row] for row in cells[2:]]
    parts = ["<table>", "<thead><tr>"]
    parts.extend(f"<th>{_escape_inline(c)}</th>" for c in header)
    parts.append("</tr></thead><tbody>")
    for row in body:
        parts.append("<tr>")
        parts.extend(f"<td>{_escape_inline(c)}</td>" for c in row)
        parts.append("</tr>")
    parts.append("</tbody></table>")
    return "".join(parts)


def markdown_to_html(markdown_text: str, title: str) -> str:
    """
    Convert the subset of markdown used by the README and the submission
    report (headings, paragraphs, lists, tables, blockquotes, separators)
    to a self-contained HTML document.
    """
    lines = markdown_text.splitlines()
    body: list = []
    paragraph: list = []
    i = 0

    def flush_paragraph():
        if paragraph:
            body.append(f"<p>{_escape_inline(' '.join(paragraph))}</p>")
            paragraph.clear()

    while i < len(lines):
        line = lines[i]

        if not line.strip():
            flush_paragraph()
            i += 1
            continue

        if line.strip() == "---":
            flush_paragraph()
            body.append("<hr/>")
            i += 1
            continue

        heading = re.match(r"^(#{1,6})\s+(.*)$", line)
        if heading:
            flush_paragraph()
            level = len(heading.group(1))
            body.append(f"<h{level}>{_escape_inline(heading.group(2))}</h{level}>")
            i += 1
            continue

        if line.lstrip().startswith("|") and i + 1 < len(lines) and re.match(r"^\s*\|[\s:|-]+\|\s*$", lines[i + 1]):
            flush_paragraph()
            table_lines = [line]
            i += 1
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                table_lines.append(lines[i])
                i += 1
            body.append(_table_to_html(table_lines))
            continue

        if line.lstrip().startswith(">"):
            flush_paragraph()
            quote = [line.lstrip()[1:].strip()]
            i += 1
            while i < len(lines) and lines[i].lstrip().startswith(">"):
                quote.append(lines[i].lstrip()[1:].strip())
                i += 1
            body.append(f"<blockquote><p>{_escape_inline(' '.join(quote))}</p></blockquote>")
            continue

        list_item = re.match(r"^(\s*)[-*]\s+(.*)$", line)
        if list_item:
            flush_paragraph()
            items = [list_item.group(2)]
            i += 1
            while i < len(lines) and re.match(r"^\s*[-*]\s+", lines[i]):
                items.append(re.match(r"^\s*[-*]\s+(.*)$", lines[i]).group(1))
                i += 1
            body.append("<ul>")
            body.extend(f"<li>{_escape_inline(item)}</li>" for item in items)
            body.append("</ul>")
            continue

        paragraph.append(line.strip())
        i += 1

    flush_paragraph()

    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return (
        "<!DOCTYPE html><html><head><meta charset=\"utf-8\"/>"
        f"<title>{html.escape(title)}</title>"
        "<style>"
        "body{font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;"
        "max-width:900px;margin:2rem auto;padding:0 1rem;line-height:1.5;color:#222}"
        "h1,h2,h3{border-bottom:1px solid #ddd;padding-bottom:.3rem}"
        "table{border-collapse:collapse;width:100%;margin:1rem 0}"
        "th,td{border:1px solid #ccc;padding:0.4rem 0.6rem;text-align:left}"
        "th{background:#f5f5f5}"
        "blockquote{border-left:4px solid #f0ad4e;background:#fcf8f2;margin:1rem 0;padding:0.5rem 1rem}"
        "code{background:#f4f4f4;padding:0.1rem 0.3rem;border-radius:3px}"
        "footer{margin-top:2rem;color:#888;font-size:0.85rem}"
        "</style></head><body>"
        + "".join(body)
        + f"<footer>Generated by MitoCube on {generated}</footer>"
        "</body></html>"
    )


def build_sample_list_tsv(rows) -> str:
    """
    Build the tab-separated sample list from the sample export rows,
    mirroring the txt file the submission samples page offers for download.
    """
    if not rows:
        return ""
    columns = []
    for row in rows:
        for key in row:
            if key not in columns:
                columns.append(key)
    fixed_columns = ["sample_name", "sample_tag", "replicate", "genotype"]
    ordered_columns = (
        [c for c in fixed_columns if c in columns]
        + [c for c in columns if c not in fixed_columns]
    )
    lines = ["\t".join(ordered_columns)]
    lines.extend(
        "\t".join("" if row.get(col) is None else str(row.get(col)) for col in ordered_columns)
        for row in rows
    )
    return "\n".join(lines)


def _fake_uniprot_accession(sequence) -> str:
    """Builds a deterministic fake UniProt-style accession (10 characters, the A0A
    prefix of unreviewed entries) from the sequence itself, not from the name:
    the stored sequence tag is the SHA-256 hash of the normalized sequence, and the
    accession is "A0A" + its first 6 hex characters + "1" as a fixed check digit.
    The same sequence therefore always yields the same accession (across submissions,
    exports and time), renaming does not change it, and two different sequences only
    collide if their hashes share the first 6 hex characters (~1 : 16.8 million).
    See docs/submission-sequences.md for details."""
    hex_part = sequence.tag.replace("seq_", "").upper()
    return "A0A" + hex_part[0:6].ljust(6, "0") + "1"


def _uniprot_entry_name(sequence) -> str:
    """Builds a UniProt-style entry name from the sequence name (e.g. transgene GFP
    -> TRANSGENE_GFP, sanitized to [A-Z0-9_], at most 20 characters) or a generic
    one (USER_SEQUENCE) if the sequence has no name. Unlike the accession, the entry
    name follows the name and is per-submission metadata on the HAS_SEQUENCE edge."""
    if not sequence.name:
        return "USER_SEQUENCE"
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", sequence.name).strip("_").upper()
    return (cleaned or "USER_SEQUENCE")[:20]


def _sequence_as_fasta_lines(sequence) -> str:
    """Builds the FASTA lines of a single additional sequence: a UniProt format
    style header (e.g. >tr|A0A1B2C3D4F|TRANSGENE_GFP transgene GFP OS=unassigned OX=0 SV=1)
    with a fake uniprot accession derived from the sequence itself (SHA-256 of the
    normalized sequence, see _fake_uniprot_accession and docs/submission-sequences.md),
    followed by the sequence wrapped at 60 characters."""
    accession = _fake_uniprot_accession(sequence)
    entry_name = _uniprot_entry_name(sequence)
    description = sequence.name if sequence.name else entry_name
    header = f">tr|{accession}|{entry_name} {description} OS=unassigned OX=0 SV=1"
    lines = [header]
    content = sequence.sequence
    for idx in range(0, len(content), 60):
        lines.append(content[idx:idx + 60])
    return lines


def _fasta_as_yaml_block(sequence) -> str:
    """Formats the FASTA lines of a sequence as the indented block of a YAML block
    scalar (sequence: |), so the sequence itself is stored in the config.yml in
    FASTA format."""
    return "".join(f"      {line}\n" for line in _sequence_as_fasta_lines(sequence))


def build_sequences_fasta(sequences) -> str:
    """Builds a FASTA string of the additional sequences of a submission (e.g. a
    transgene without a UniProt entry). The header is the sequence tag followed by
    the optional name given in the submission."""
    lines = []
    for sequence in sequences:
        lines.extend(_sequence_as_fasta_lines(sequence))
    return "\n".join(lines) + "\n"


def _iter_folders(structure: Optional[Dict], prefix: str = ""):
    """Yield all folder paths (including empty ones) defined by the structure."""
    if not structure:
        return
    for name, subfolders in structure.items():
        path = f"{prefix}{name}/"
        yield path
        yield from _iter_folders(subfolders, prefix=path)


def build_submission_archive_zip(submission_tag: str, db) -> bytes:
    """
    Build the archive zip for a submission in memory.

    Parameters
    ----------
    submission_tag : str
        The tag of the submission.
    db : DatabaseABC
        The database connection used to generate the state report.

    Returns
    -------
    bytes
        The zip file content.
    """
    settings = get_submission_archive_settings()

    report_markdown = export_submission_to_markdown(submission_tag=submission_tag, db=db)
    readme_markdown = settings.readme_text.format(submission_tag=submission_tag)

    sample_rows = db.samples.get_samples_export_data(submission_tag=submission_tag, include_sample_name=True)
    sample_list_tsv = build_sample_list_tsv(sample_rows.to_dict(orient="records"))

    proteome_tags = db.submissions.get_proteomes(tag=submission_tag)
    submission_sequences = db.sequences.get_submission_sequences(submission_tag=submission_tag)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        root = f"{submission_tag}/"
        archive.writestr(root, "")

        for folder in _iter_folders(settings.folder_structure, prefix=root):
            archive.writestr(folder, "")

        archive.writestr(f"{root}README.md", readme_markdown)
        archive.writestr(f"{root}README.html", markdown_to_html(readme_markdown, f"{submission_tag} README"))

        report_name = f"{root}00_study/submission_report.md"
        archive.writestr(report_name, report_markdown)
        archive.writestr(f"{root}00_study/submission_report.html", markdown_to_html(report_markdown, f"{submission_tag} report"))

        proteome_config = "proteome_tags:\n" + "".join(
            f"  - {tag}\n" for tag in (proteome_tags or [])
        )
        if len(submission_sequences) > 0:
            proteome_config += "sequences:\n" + "".join(
                f"  - tag: {sequence.tag}\n"
                f"    name: {sequence.name if sequence.name else ''}\n"
                f"    sequence: |\n" + _fasta_as_yaml_block(sequence)
                for sequence in submission_sequences
            )
        archive.writestr(f"{root}03_processed/config.yml", proteome_config)

        if len(submission_sequences) > 0:
            archive.writestr(f"{root}03_processed/submission_sequences.fasta", build_sequences_fasta(submission_sequences))

        archive.writestr(f"{root}01_samples/00_metadata/sample_list.txt", sample_list_tsv)

    return buffer.getvalue()
