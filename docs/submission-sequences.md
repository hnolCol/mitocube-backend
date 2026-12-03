# Submission Sequences

Additional amino acid sequences can be attached to a submission for entries that are
not part of the proteome, e.g. a transgene without a UniProt entry. They are pasted in
the frontend during the submission or afterwards on the sequences page of a submission
(only amino acid characters in single letter code are allowed).

## Storage

```text
(:Submission)-[:HAS_SEQUENCE {created_at, user_tag, name}]->(:Sequence {tag, content, aa_length, created_at, user_tag})
```

- **Sequence identity — the tag.** The tag is `seq_` + SHA-256 of the *normalized*
  sequence (whitespace removed, upper case). The name is **not** part of the tag:
  the same sequence always maps to the same `Sequence` node (MERGE on the tag), no
  matter how it is named. Re-adding the same sequence to the same submission only
  updates the name; another submission reuses the same node with its own name on its
  own edge. The name therefore lives on the relationship (`HAS_SEQUENCE.name`) as
  per-submission metadata, not on the shared node.
- The frontend resolves names and colors of states etc. via the regular endpoints;
  sequences are read (`GET /api/submissions/{tag}/sequences`) by everyone with access
  to the submission and may only be added, renamed or removed by the creator of the
  submission and curators.

## Export (submission archive)

The per-submission archive zip exports the sequences into `03_processed/`:

- **`submission_sequences.fasta`** — one FASTA entry per sequence (sequence wrapped at
  60 characters).
- **`config.yml`** — a `sequences:` section next to `proteome_tags:` listing tag and
  name of every sequence, with the sequence itself embedded in FASTA format as a YAML
  block scalar.

### Fake UniProt accessions

The FASTA headers imitate the UniProt format with a *fake* accession:

```text
>tr|A0A4F2A9C1|TRANSGENE_GFP transgene GFP OS=unassigned OX=0 SV=1
MVSKGEEELSKGIEEF
```

The accession is derived **from the sequence itself**, not from the name:

1. normalize the sequence (whitespace removed, upper case),
2. hash it with SHA-256 (`seq_` + hexdigest — the stored sequence tag),
3. take the first 6 hex characters, prefix `A0A` (the prefix of unreviewed entries) and
   append `1` as a fixed check digit: `A0A` + 6 hex chars + `1` (10 characters).

Properties of this construction:

- **Deterministic**: the same sequence always yields the same accession — across
  submissions, exports and time (no counter, no randomness).
- **Name independent**: renaming a sequence does not change its accession.
- **Consistent across submissions**: two submissions sharing a sequence export it
  under the same accession, so downstream analyses can group by it.
- **Collision odds**: two different sequences collide only if their SHA-256 hashes
  share the first 6 hex characters (~1 : 16.8 million); the sequence content sits
  directly below the header, making a collision obvious.

The entry name is derived from the sequence name (`transgene GFP` → `TRANSGENE_GFP`,
sanitized, at most 20 characters, `USER_SEQUENCE` if unnamed). `tr|` (unreviewed) and
`OS=unassigned OX=0` mark that these are user-provided sequences, so the fake
accessions cannot be mistaken for real UniProt cross-references.
