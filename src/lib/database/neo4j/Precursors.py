from typing import List, Tuple, Optional
from neo4j import Driver, Result
import pandas as pd

from lib.database.abstract.Precursors import PrecursorsABC
from lib.database.abstract.Samples import SamplesABC
from lib.database.abstract.Cache import CacheABC
from config.models.precursors import PrecursorInsertModel, PrecursorResponseModel, parse_modification_strings, validate_modification_sites, derive_precursor_tag


def _normalize_modifications_cell(cell) -> List[str]:
    """Normalizes a 'modifications' cell of a quantification upload to a list of modification
    strings. Accepts None, a single string, a ';'-separated string ('S4:21;T8:21') or a list."""
    if cell is None or (isinstance(cell, float) and pd.isna(cell)):
        return []
    if isinstance(cell, str):
        return [part.strip() for part in cell.split(';') if part.strip()]
    if isinstance(cell, (list, tuple)):
        return [str(part).strip() for part in cell if str(part).strip()]
    raise ValueError(f"Cannot interpret the modifications cell '{cell}'.")


class Neo4JPrecursors(PrecursorsABC):

    def __init__(self, driver: Driver, samples: SamplesABC, cache: CacheABC = None) -> None:
        self._driver = driver
        self._samples = samples
        self.cache = cache

    def count(self, submission_tag: str = None) -> int:
        """Counts the number of precursors. If a submission tag is given, only counts precursors associated with that submission (e.g. that were quantified).

        Parameters
        ----------
        submission_tag : str, optional
            The tag of the submission to count precursors for. If None, counts all precursors, by default None.

        Returns
        -------
        int
            The number of precursors.
        """
        query = "MATCH (p:Precursor) "

        if submission_tag is not None:
            query += "WHERE (p)<-[:QUANTIFIED]-(:Sample)<-[:HAS_SAMPLE]-(:Submission {tag : $submission_tag}) "
        query += "RETURN count(p) "

        r = self._driver.execute_query(query, submission_tag=submission_tag, result_transformer_=Result.value)
        return r[0]

    def count_by_protein_group(self, protein_group_tag: str, submission_tag: str = None) -> int:
        """Counts the number of precursors associated with a given protein group.
        If a submission tag is given, only precursors quantified in that submission are counted.

        Parameters
        ----------
        protein_group_tag : str
            The tag of the protein group to count precursors for.
        submission_tag : str, optional
            If provided, only precursors quantified in the given submission are counted, by default None.

        Returns
        -------
        int
            The number of precursors associated with the protein group.
        """
        query = "MATCH (pg:ProteinGroup {tag : $protein_group_tag})-[:HAS_PRECURSOR]->(p:Precursor) "

        if submission_tag is not None:
            query += "WHERE EXISTS {(p)<-[:QUANTIFIED]-(:Sample)<-[:HAS_SAMPLE]-(submission:Submission {tag : $submission_tag})} "
        query += "RETURN count(p) "

        r = self._driver.execute_query(query, protein_group_tag=protein_group_tag, submission_tag=submission_tag, result_transformer_=Result.value)
        return r[0]

    def exists(self, tag: str) -> bool:
        query = (
            "WITH EXISTS {(p:Precursor {tag : $tag})} as precursor_exists "
            "RETURN precursor_exists "
        )
        r = self._driver.execute_query(query, tag=tag, result_transformer_=Result.value)
        return r[0]

    def find(self, search_string: str, submission_tag: str = None, limit: int = None, provide_protein_info: bool = False) -> List[str] | List[Tuple[str, List[str]]]:
        """Finds all precursors matching the search string.

        Parameters
        ----------
        search_string : str, optional
            The search string to match against precursor tags (sequence followed by charge state). The search string is transformed to upper case. If None, the first precursor tags up to the limit are returned, by default None.
        submission_tag : str, optional
            If provided, only precursors associated/quantified in the given submission are returned, by default None.
        limit : int, optional
            The maximum number of results to return. If None, all matching precursors are returned.
        provide_protein_info : bool, optional
            If True, returns a list of tuples with the precursor tag and a list of associated protein group tags, by default False.

        Returns
        -------
        List[str] | List[Tuple[str, List[str]]]
            A list of matching precursor tags.
            If provide_protein_info is True, returns a list of tuples with the precursor tag and a list of associated protein group tags.
        """
        tag_clause = "p.tag CONTAINS $search_string" if search_string is not None else None
        where_clauses = []
        if submission_tag is not None:
            where_clauses.append("EXISTS {(p)<-[:QUANTIFIED]-(:Sample)<-[:HAS_SAMPLE]-(submission:Submission {tag : $submission_tag})}")
        if tag_clause is not None:
            where_clauses.append(tag_clause)
        if provide_protein_info:
            query = "MATCH (p:Precursor)<-[:HAS_PRECURSOR]-(pg:ProteinGroup) "
            if where_clauses:
                query += "WHERE " + " AND ".join(where_clauses) + " "
            query += "RETURN p.tag, collect(distinct pg.tag) as protein_groups "
        else:
            query = "MATCH (p:Precursor) "
            if where_clauses:
                query += "WHERE " + " AND ".join(where_clauses) + " "
            query += "RETURN p.tag "

        if limit is not None:
            query += "LIMIT $limit "
        search_string = search_string.upper() if search_string is not None else None
        if provide_protein_info:
            r = self._driver.execute_query(query, search_string=search_string, limit=limit, result_transformer_=Result.values, routing_="r", submission_tag=submission_tag)
            return [(ri[0], ri[1]) for ri in r]
        else:
            r = self._driver.execute_query(query, search_string=search_string, limit=limit, result_transformer_=Result.value, routing_="r", submission_tag=submission_tag)
            return [ri for ri in r]

    def get(self, tag: str) -> PrecursorResponseModel:
        """Returns a precursor by its tag (sequence.charge). The protein_group_tag is the protein group
        associated with the precursor that has the least proteins connected to itself (e.g. the protein group
        consisting of a single protein). All associated protein groups are returned in protein_group_tags.

        Parameters
        ----------
        tag : str
            The precursor tag (sequence followed by the charge state).

        Returns
        -------
        PrecursorResponseModel
            The precursor model.
        """
        query = (
            "MATCH (p:Precursor {tag : $tag})<-[:HAS_PRECURSOR]-(pg:ProteinGroup) "
            "WITH p, collect(pg.tag) as protein_group_tags "
            "WITH p, protein_group_tags, EXISTS {(p)<-[:QUANTIFIED]-(s:Sample)} as quantified, "
            "[(pg:ProteinGroup)-[:HAS_PRECURSOR]->(p) | [pg.tag, count {(pg)-[:HAS_PROTEINS]->(:Protein)}]][..] as pg_sizes, "
            "[(p)-[c:CARRIES]->(m:Modification) | c.residue + toString(c.position) + ':' + toString(m.unimod_id)] as modifications "
            "RETURN p.tag as tag, p.sequence as sequence, p.charge as charge, p.mz as mz, p.im as im, "
            "protein_group_tags, quantified, pg_sizes, modifications"
        )

        r = self._driver.execute_query(query, tag=tag, routing_="r", result_transformer_=Result.data)

        if not r:
            raise ValueError(f"Precursor with tag {tag} not found.")

        data = r[0]
        pg_sizes = data.pop("pg_sizes", [])
        data["protein_group_tag"] = None
        if pg_sizes:
            data["protein_group_tag"] = min(pg_sizes, key=lambda x: x[1])[0]
        return PrecursorResponseModel(**data)

    def get_by_protein_group(self, protein_group_tag: str, submission_tag: str = None, limit: int = None) -> List[PrecursorResponseModel]:
        """Returns all precursors associated with a given protein group.

        Parameters
        ----------
        protein_group_tag : str
            The tag of the protein group to retrieve precursors for.
        submission_tag : str, optional
            If provided, only precursors quantified in the given submission are returned, by default None.
        limit : int, optional
            The maximum number of results to return. If None, all precursors are returned.

        Returns
        -------
        List[PrecursorResponseModel]
            The precursor models associated with the protein group.
        """
        query = (
            "MATCH (pg:ProteinGroup {tag : $protein_group_tag})-[:HAS_PRECURSOR]->(p:Precursor) "
        )

        if submission_tag is not None:
            query += "WHERE EXISTS {(p)<-[:QUANTIFIED]-(:Sample)<-[:HAS_SAMPLE]-(submission:Submission {tag : $submission_tag})} "

        query += (
            "RETURN p.tag as tag, p.sequence as sequence, p.charge as charge, p.mz as mz, p.im as im, "
            "pg.tag as protein_group_tag, "
            "EXISTS {(p)<-[:QUANTIFIED]-(s:Sample)} as quantified "
            "ORDER BY p.tag "
        )

        if limit is not None:
            query += "LIMIT $limit "

        r = self._driver.execute_query(query, protein_group_tag=protein_group_tag, submission_tag=submission_tag, limit=limit, routing_="r", result_transformer_=Result.data)
        results = [PrecursorResponseModel(**ri) for ri in r]
        if results:
            return results

        # Fallback for databases populated via quantification upload only: Precursor nodes then
        # carry just a tag (sequence.charge) with no link to proteins, so map them onto the
        # protein group's protein sequences by containment.
        query = (
            "MATCH (pg:ProteinGroup {tag : $protein_group_tag})-[:HAS_PROTEINS]->(prot:Protein)-[:HAS_SEQUENCE]->(seq:Sequence) "
            "MATCH (p:Precursor) WHERE seq.content CONTAINS split(p.tag, '.')[0] "
        )
        if submission_tag is not None:
            query += "AND EXISTS {(p)<-[:QUANTIFIED]-(:Sample)<-[:HAS_SAMPLE]-(submission:Submission {tag : $submission_tag})} "
        query += (
            "RETURN DISTINCT p.tag as tag, split(p.tag, '.')[0] as sequence, toInteger(split(p.tag, '.')[1]) as charge, "
            "null as mz, null as im, pg.tag as protein_group_tag, "
            "EXISTS {(p)<-[:QUANTIFIED]-(s:Sample)} as quantified "
            "ORDER BY p.tag "
        )
        if limit is not None:
            query += "LIMIT $limit "

        r = self._driver.execute_query(query, protein_group_tag=protein_group_tag, submission_tag=submission_tag, limit=limit, routing_="r", result_transformer_=Result.data)
        return [PrecursorResponseModel(**ri) for ri in r]

    def get_abundance(self, tag: str, submission_tags: List[str] = None) -> pd.DataFrame:
        """Retrieves the abundance data of a precursor by its tag.

        Parameters
        ----------
        tag : str
            The tag of the precursor to retrieve.
        submission_tags : List[str], optional
            A list of submission tags to filter the abundance data by, by default None (all submissions).

        Returns
        -------
        pd.DataFrame
            DataFrame containing the abundance data of the precursor.
                Headers:
                - precursor_tag: The tag of the precursor.
                - sample_tag: The tag of the sample.
                - submission_tag: The tag of the submission.
                - value: The abundance value of the precursor in the sample.

        Raises
        ------
        ValueError
            If the precursor with the given tag does not exist.
        """
        if not self.exists(tag=tag):
            raise ValueError(f"Precursor with tag {tag} does not exist.")

        if self.cache is not None:
            cache_key = self.cache.calculate_key([tag, submission_tags if submission_tags is not None else "None"])
            if self.cache.exists(cache_key):
                return self.cache.get(cache_key)

        query = "MATCH (p:Precursor {tag : $tag})<-[r:QUANTIFIED]-(s:Sample)<-[:HAS_SAMPLE]-(sub:Submission)"

        if submission_tags is not None:
            query += " WHERE sub.tag IN $submission_tags "
        query += "RETURN p.tag as precursor_tag, s.tag as sample_tag, sub.tag as submission_tag, r.value as value"

        r = self._driver.execute_query(query, tag=tag, submission_tags=submission_tags, result_transformer_=Result.to_df, routing_="r")
        if r.empty:
            raise ValueError(f"No abundance data found for precursor with tag {tag}.")
        if self.cache is not None:
            self.cache.insert(cache_key, r)
        return r

    def insert(self, protein_group_tags: List[str], peptide_sequence: str, charge: int, mz: float = None, im: float = None) -> bool:
        """Inserts a precursor into the database. The precursor tag is derived from the
        peptide sequence and the charge state (sequence.charge). The precursor is connected
        to the given protein groups.

        Parameters
        ----------
        protein_group_tags : List[str]
            The tags of the protein groups associated with the precursor.
        peptide_sequence : str
            The amino acid sequence of the peptide underlying the precursor.
        charge : int
            The charge state of the precursor.
        mz : float, optional
            The mass-to-charge ratio of the precursor, by default None.
        im : float, optional
            The ion mobility value of the precursor (e.g. from timsTOF instruments), by default None.

        Returns
        -------
        bool
            True if the insertion was successful, False otherwise.
        """
        precursor_tag = f"{peptide_sequence}.{charge}"

        query = (
            "MERGE (p:Precursor {tag: $precursor_tag}) "
            "SET p.sequence = $peptide_sequence, p.charge = $charge, p.created_at = timestamp() "
            "SET p.mz = CASE WHEN $mz IS NOT NULL THEN $mz ELSE p.mz END, "
            "p.im = CASE WHEN $im IS NOT NULL THEN $im ELSE p.im END "
            "WITH p "
            "UNWIND $protein_group_tags as protein_group_tag "
            "MATCH (pg:ProteinGroup {tag: protein_group_tag}) "
            "MERGE (p)<-[r:HAS_PRECURSOR]-(pg) "
            "SET r.created_at = timestamp() "
            "RETURN count(p) > 0"
        )

        r = self._driver.execute_query(query, precursor_tag=precursor_tag, peptide_sequence=peptide_sequence, charge=charge, mz=mz, im=im, protein_group_tags=protein_group_tags, routing_="w", result_transformer_=Result.value)
        return r[0]

    def _check_modification_unimod_ids(self, unimod_ids: List[int]) -> None:
        """Raises ValueError if any of the UniMod ids does not exist as a Modification node.
        Modifications are referenced by UniMod id, so unknown ids would silently create
        precursors without their [:CARRIES] edges."""
        if not unimod_ids:
            return
        existing = self._driver.execute_query(
            "MATCH (m:Modification:Trait) WHERE m.unimod_id IN $unimod_ids RETURN DISTINCT m.unimod_id",
            unimod_ids=list(set(unimod_ids)),
            routing_="r",
            result_transformer_=Result.value,
        )
        missing = sorted(set(unimod_ids) - set(existing))
        if missing:
            raise ValueError(
                f"No Modification with UniMod id(s) {missing} exists. "
                "Insert the modifications first (e.g. via /api/modifications)."
            )

    def bulk_insert(self, precursors: List[PrecursorInsertModel], batch_size: int = 1000, transaction_batch_size: int = 400) -> int:
        """Bulk inserts a list of precursors into the database. The precursor tags are derived from the
        peptide sequence, the charge state and the modification sites (sequence.charge[_residue+position:unimod_id]*).
        The precursors are connected to their respective protein groups and modified precursors are
        connected to their Modification nodes (:Modification:Trait) via [:CARRIES] edges that carry the
        position and the residue. Precursors that already exist are merged.

        The input is chunked on the client side (batch_size) and each chunk is inserted using a
        CALL { ... } IN TRANSACTIONS subquery so that Neo4J commits the insert in smaller
        transactions (transaction_batch_size), avoiding memory errors for large inputs
        (e.g. 90K precursors per sample).

        Parameters
        ----------
        precursors : List[PrecursorInsertModel]
            The precursors to insert.
        batch_size : int, optional
            The number of precursors sent to the database per query, by default 1000
        transaction_batch_size : int, optional
            The number of rows per internal transaction (IN TRANSACTIONS OF ... ROWS), by default 400

        Returns
        -------
        int
            The number of inserted precursors.

        Raises
        ------
        ValueError
            If a referenced UniMod id does not exist as a Modification node.
        """
        self._check_modification_unimod_ids([
            site.unimod_id
            for precursor in precursors
            for site in parse_modification_strings(precursor.modifications)
        ])
        precursors_data = [p.model_dump() for p in precursors]
        for precursor_data in precursors_data:
            precursor_data["modifications"] = [
                site.model_dump() for site in parse_modification_strings(precursor_data["modifications"])
            ]
        total = 0
        query = f"""
        CALL () {{
            UNWIND $precursors as precursor
            MERGE (p:Precursor {{tag: precursor.tag}})
            SET p.sequence = precursor.sequence, p.charge = precursor.charge, p.created_at = timestamp()
            SET p.mz = CASE WHEN precursor.mz IS NOT NULL THEN precursor.mz ELSE p.mz END,
                p.im = CASE WHEN precursor.im IS NOT NULL THEN precursor.im ELSE p.im END
            WITH p, precursor
            UNWIND precursor.protein_group_tags as protein_group_tag
            MATCH (pg:ProteinGroup {{tag: protein_group_tag}})
            MERGE (p)<-[r:HAS_PRECURSOR]-(pg)
            SET r.created_at = timestamp()
            RETURN count(r) AS created
        }} IN TRANSACTIONS OF {transaction_batch_size} ROWS
        RETURN sum(created) AS total
        """
        carries_query = f"""
        CALL () {{
            UNWIND $precursors as precursor
            MATCH (p:Precursor {{tag: precursor.tag}})
            UNWIND precursor.modifications as mod
            MATCH (m:Modification:Trait {{unimod_id: mod.unimod_id}})
            MERGE (p)-[c:CARRIES]->(m)
            SET c.position = mod.position, c.residue = mod.residue, c.created_at = timestamp()
            RETURN count(c) AS created
        }} IN TRANSACTIONS OF {transaction_batch_size} ROWS
        RETURN sum(created) AS total
        """
        with self._driver.session() as session:
            for i in range(0, len(precursors_data), batch_size):
                batch = precursors_data[i:i+batch_size]
                result = session.run(
                    query,
                    precursors=batch
                )
                record = result.single()
                total += record["total"] if record else 0
                session.run(
                    carries_query,
                    precursors=batch
                )
        return total

    def is_quantified(self, precursor_tag: str) -> bool:
        """Checks if a precursor is quantified.

        Parameters
        ----------
        precursor_tag : str
            The tag of the precursor to check.

        Returns
        -------
        bool
            True if the precursor is quantified, False otherwise.
        """
        query = (
            "MATCH (p:Precursor {tag: $precursor_tag})<-[:QUANTIFIED]-(s:Sample) "
            "RETURN COUNT(s) > 0"
        )

        r = self._driver.execute_query(query, precursor_tag=precursor_tag, routing_="r", result_transformer_=Result.value)
        return r[0]

    def insert_quantification_data_from_df(self, submission_tag: str, sample_tag: str, quantification_data: pd.DataFrame) -> int:
        """Inserts quantification data for multiple precursors for a specific sample.

        Parameters
        ----------
        submission_tag : str
            The tag of the submission to which the quantification data belongs.
        sample_tag : str
            The tag of the sample for which the quantification data is being inserted.
        quantification_data : pd.DataFrame
            DataFrame containing the quantification data with columns:
                - tag (precursor tag)
                - value (quantification value, log2 intensity).
                - score (score for the identification of the precursor, optional).
                - retention_time (retention time of the precursor, optional).

        Returns
        -------
        int
            The number of quantification entries inserted.

        Raises
        ------
        ValueError
            If the DataFrame does not contain the required columns or if the sample does not exist.
            If the sample does not exist, no data will be inserted and 0 is returned.
        """
        if not all(column in quantification_data.columns for column in ['tag', 'value']):
            raise ValueError("DataFrame must contain 'tag' and 'value' columns.")
        quantification_data = quantification_data.copy()
        if 'modifications' in quantification_data.columns:
            quantification_data['modifications'] = quantification_data['modifications'].apply(_normalize_modifications_cell)
        else:
            quantification_data['modifications'] = [[] for _ in range(len(quantification_data))]
        quantification_data = quantification_data.dropna(subset=['tag', 'value'])

        if quantification_data.empty:
            return 0
        if not self._samples.exists(tag=sample_tag):
            raise ValueError(f"Sample with tag {sample_tag} does not exist.")

        sample_tag = self._samples._get_sample_tag(sample_tag, submission_tag)
        if not self._samples.exists(tag=sample_tag):
            raise ValueError(f"Sample with tag {sample_tag} does not exist.")

        modified_mask = quantification_data['modifications'].apply(lambda mods: len(mods) > 0)
        if modified_mask.any():
            modified_rows = quantification_data[modified_mask].copy()
            self._upsert_modified_precursors(modified_rows)
            # the quantification query matches precursors by tag, so the derived tags replace the provided ones
            quantification_data.loc[modified_mask, 'tag'] = modified_rows['tag'].values

        query = (
            "MATCH (s:Submission {tag: $submission_tag})-[:HAS_SAMPLE]->(sample:Sample {tag: $sample_tag}) "
            "UNWIND $quantification_data as data "
            "MATCH (p:Precursor {tag: data.tag}) "
            "MERGE (p)<-[r:QUANTIFIED]-(sample) "
            "SET r.value = data.value, r.created_at = timestamp(), r.score = data.score, r.retention_time = data.retention_time "
            "RETURN COUNT(r)"
        )

        r = self._driver.execute_query(query,
                                       submission_tag=submission_tag,
                                       sample_tag=sample_tag,
                                       quantification_data=quantification_data.drop(columns=['modifications']).to_dict(orient="records"),
                                       routing_="w",
                                       result_transformer_=Result.value)
        return r[0] if len(r) > 0 else 0

    def _upsert_modified_precursors(self, modified_rows: pd.DataFrame) -> None:
        """Upserts the modified precursors of a quantification upload before the quantification
        is inserted: merges the Precursor node (tag derived from sequence, charge and modification
        sites), creates the [:CARRIES] edges to the Modification nodes (:Modification:Trait) and
        optionally links the protein group given in the 'protein_group_tag' column via [:HAS_PRECURSOR].
        Requires the columns 'sequence' and 'charge' on the modified rows. Raises ValueError if a
        modification string is invalid, the residue does not match the sequence, a referenced UniMod
        id does not exist or the sequence/charge is missing."""
        missing_columns = [column for column in ['sequence', 'charge'] if column not in modified_rows.columns]
        if missing_columns:
            raise ValueError(f"Modified precursor rows require the columns {missing_columns} so the tag and the [:CARRIES] edges can be derived.")

        records = []
        for _, row in modified_rows.iterrows():
            sequence = str(row['sequence']).strip().upper()
            sites = parse_modification_strings(row['modifications'])
            validate_modification_sites(sequence, sites)
            records.append({
                'tag': derive_precursor_tag(sequence, row['charge'], sites),
                'sequence': sequence,
                'charge': int(row['charge']),
                'mz': row.get('mz') if 'mz' in modified_rows.columns and pd.notna(row.get('mz')) else None,
                'im': row.get('im') if 'im' in modified_rows.columns and pd.notna(row.get('im')) else None,
                'protein_group_tag': row.get('protein_group_tag') if 'protein_group_tag' in modified_rows.columns and pd.notna(row.get('protein_group_tag')) else None,
                'modifications': [site.model_dump() for site in sites],
            })

        self._check_modification_unimod_ids([
            record_mod['unimod_id']
            for record in records
            for record_mod in record['modifications']
        ])
        modified_rows.loc[:, 'tag'] = [record['tag'] for record in records]

        query = (
            "UNWIND $records as rec "
            "MERGE (p:Precursor {tag: rec.tag}) "
            "SET p.sequence = rec.sequence, p.charge = rec.charge, p.created_at = timestamp() "
            "SET p.mz = CASE WHEN rec.mz IS NOT NULL THEN rec.mz ELSE p.mz END, "
            "    p.im = CASE WHEN rec.im IS NOT NULL THEN rec.im ELSE p.im END "
            "WITH p, rec "
            "UNWIND rec.modifications as mod "
            "MATCH (m:Modification:Trait {unimod_id: mod.unimod_id}) "
            "MERGE (p)-[c:CARRIES]->(m) "
            "SET c.position = mod.position, c.residue = mod.residue, c.created_at = timestamp() "
            "WITH DISTINCT p, rec "
            "OPTIONAL MATCH (pg:ProteinGroup {tag: rec.protein_group_tag}) "
            "FOREACH (_ IN CASE WHEN pg IS NOT NULL THEN [1] ELSE [] END | "
            "    MERGE (p)<-[h:HAS_PRECURSOR]-(pg) "
            "    SET h.created_at = timestamp()) "
            "RETURN count(p)"
        )
        self._driver.execute_query(query, records=records, routing_="w", result_transformer_=Result.value)
