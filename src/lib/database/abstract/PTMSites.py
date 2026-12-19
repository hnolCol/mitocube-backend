from __future__ import annotations
from abc import abstractmethod, ABC
from typing import List, Dict, Optional
import pandas as pd
import pandas as pd
from config.models.ptms import PTMSiteInsertModel, PTMSiteResponseModel, PTMSiteTextModel


class PTMSitesABC(ABC):
    """
    Abstract class to handle post translational modification (PTM) sites.
    A PTM site is a modification at a specific position of a protein, e.g. the
    phosphorylation of serine 473 in AKT1. The tag is derived and validated from the
    protein tag (or the protein group tag for group level identifications), the position
    and the modification, e.g. P12345_S473_PHOSPHO.
    A site is linked to the protein group it was identified in via [:OF_PROTEIN_GROUP]
    and is supported by one or multiple modified precursors via [:SUPPORTED_BY].
    Sites are quantified per sample via a [:QUANTIFIED] relationship that carries the
    value (log2 intensity), the score and the site_localization (localization probability).
    """

    @abstractmethod
    def count(self, submission_tag : str = None) -> int:
        """
        Counts the number of PTM sites, optionally within a submission.
        """

    @abstractmethod
    def exists(self, tag : str) -> bool:
        """
        Checks if a tag is associated with a PTM site.
        """

    @abstractmethod
    def find(self, search_string : Optional[str] = None, submission_tag : str = None, limit : int = None) -> List[str]:
        """
        Finds all PTM sites matching the search string, optionally within a submission. If the search string is None, the first PTM site tags up to the limit are returned.
        """

    @abstractmethod
    def get(self, tag : str) -> PTMSiteResponseModel:
        """
        Returns a PTM site by its tag.
        """

    @abstractmethod
    def insert(self, ptm_site : PTMSiteInsertModel) -> bool:
        """
        Inserts a PTM site into the database. The site is linked to the protein group
        via [:OF_PROTEIN_GROUP] and to the supporting precursors via [:SUPPORTED_BY].
        Existing tags are merged.
        """

    @abstractmethod
    def bulk_insert(self, ptm_sites : List[PTMSiteInsertModel], batch_size : int = 1000, transaction_batch_size : int = 400) -> Dict:
        """
        Bulk inserts PTM sites. Like the precursor bulk insert this is a library level
        entity insert, the per submission/sample quantification is inserted separately via
        insert_quantification_data_from_df.
        Sites whose protein group does not exist are skipped and reported as not_found.
        Supporting precursors that do not exist are skipped and reported as
        precursor_links_not_created.

        Returns
        -------
        Dict
            A report with the number of inserted sites (valid), skipped sites (not_found)
            and skipped precursor links (precursor_links_not_created).
        """

    @abstractmethod
    def is_quantified(self, tag : str) -> bool:
        """
        Checks if a PTM site is quantified.
        """

    @abstractmethod
    def get_abundance(self, tag : str, submission_tags : List[str] = None) -> pd.DataFrame:
        """
        Retrieves the abundance of a PTM site by its tag, optionally filtered by submissions.
        """

    @abstractmethod
    def insert_quantification_data_from_df(self, submission_tag : str, sample_tag : str, quantification_data : pd.DataFrame) -> int:
        """
        Inserts quantification data for PTM sites. The DataFrame requires the columns
        'tag' (PTM site tag) and 'value'. Optional columns are 'score' and
        'site_localization'. Sites that do not exist are skipped.
        """

    @abstractmethod
    def get_precursor_count(self, tag : str) -> int:
        """
        Returns the number of distinct precursors supporting the PTM site ([:SUPPORTED_BY]).
        """

    @abstractmethod
    def has_collapsed_sites(self, submission_tag : str) -> bool:
        """
        Returns True if the submission has modified precursor quantifications that would
        produce collapsed site level features (a quantified precursor supporting a site
        whose modification it carries via [:CARRIES]). This is independent of the uploaded
        site quantification ([:QUANTIFIED] on the site itself).
        """

    @abstractmethod
    def get_texts(self, tags : List[str]) -> List[dict]:
        """
        Resolves display texts for PTM site tags and multi-site feature tags in bulk,
        e.g. 'P12345_473_PHOSPHO' -> 'AKT1 S473 PHOSPHO' and
        'P12345_473+489_PHOSPHO' -> 'AKT1 S473+S489 PHOSPHO'. The text always uses the gene name
        of the site's protein; if no gene name is available the raw tag is returned instead of
        a protein tag. Unknown tags resolve to themselves (kind 'unknown').
        Returns a list of dicts (tag, kind, text, gene_name, protein_group_tag, position,
        positions, residue, modification, unimod_id), one per requested tag, in input order.
        """

    @abstractmethod
    def collapse(self, submission_tag : str, aggregation : str = "sum", sample_tags : List[str] = None, use_sample_tags : bool = True, unimod_ids : List[int] = None) -> tuple:
        """
        Collapses the modified precursor quantifications of a submission to site level features.

        Single sites are quantified from their uniquely assignable supporting precursors: a
        precursor contributes to a site iff it carries the site's modification (via [:CARRIES])
        at exactly one position. The multiplicity is counted per modification (the number of
        CARRIES edges to the same Modification node): a precursor carrying phosphorylation at
        one position plus e.g. methionine oxidation elsewhere (ox + phospho) still counts as
        unique evidence for its single phospho site (and for its single oxidation site), while
        a precursor carrying the SAME modification at multiple positions (e.g. doubly
        phosphorylated) contributes to no single site and instead forms its own multi-site
        feature (e.g. P12345_473+489_PHOSPHO) which maps to each of its constituent sites.
        Mixed-modification combinations never form their own feature. A site has a value for a
        sample iff at least one supporting precursor is quantified in it (no NaN is written;
        missing values are the non-existence of the [:QUANTIFIED] link).

        Multiple supporting precursors are aggregated by sum (default) or mean.
        When unimod_ids is given, only features of these modifications (UniMod ids) are
        returned, so e.g. a phospho-only analysis is not mixed with oxidation sites.
        None (default) keeps all modifications.

        Returns
        -------
        tuple
            (pd.DataFrame, List[dict]) : the long-format DataFrame with the columns
            'feature_tag', 'sample_tag', 'sample_index' and 'value', and the feature metadata
            (feature_tag, kind ('site' or 'multi_site'), maps_to, protein_group_tag,
            precursor_count, modification).
        """
