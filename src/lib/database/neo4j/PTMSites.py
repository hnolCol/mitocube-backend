from __future__ import annotations
import re
from typing import List, Dict, Optional
from neo4j import Driver, Result
import pandas as pd
from lib.database.abstract.PTMSites import PTMSitesABC
from lib.database.abstract.Samples import SamplesABC
from config.models.ptms import PTMSiteInsertModel, PTMSiteResponseModel, build_multi_site_feature_tag

MULTI_SITE_TAG_PATTERN = re.compile(r"^(?P<protein_tag>[^_]+)_(?P<positions>\d+(?:\+\d+)*)_(?P<modification>.+)$")


class Neo4JPTMSites(PTMSitesABC):

    def __init__(self, driver : Driver, samples : SamplesABC, protein_groups = None, precursors = None) -> None:
        self._driver = driver
        self._samples = samples
        self._protein_groups = protein_groups
        self._precursors = precursors


    def _protein_group_exists(self, tag : str) -> bool:
        if self._protein_groups is not None:
            return self._protein_groups.exists(tag = tag)
        query = (
            "MATCH (pg:ProteinGroup {tag : $tag}) "
            "RETURN count(pg) > 0 as exists "
        )
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value, tag = tag)
        return r.records[0]


    def _precursor_exists(self, tag : str) -> bool:
        if self._precursors is not None:
            return self._precursors.exists(tag = tag)
        query = (
            "MATCH (pre:Precursor {tag : $tag}) "
            "RETURN count(pre) > 0 as exists "
        )
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value, tag = tag)
        return r.records[0]


    def exists(self, tag : str) -> bool:
        query = (
            "MATCH (ptm:PTMSite {tag : $tag}) "
            "RETURN count(ptm) > 0 as exists "
        )
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value, tag = tag)
        return r.records[0]


    def count(self, submission_tag : str = None) -> int:
        if submission_tag is not None:
            query = (
                "MATCH (s:Submission {tag : $submission_tag})-[:HAS_SAMPLE]->(:Sample)-[:QUANTIFIED]->(ptm:PTMSite) "
                "RETURN count(DISTINCT ptm) as count "
            )
            r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value, submission_tag = submission_tag)
            return r.records[0]
        query = (
            "MATCH (ptm:PTMSite) "
            "RETURN count(ptm) as count "
        )
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value)
        return r.records[0]


    def find(self, search_string : Optional[str] = None, submission_tag : str = None, limit : int = None) -> List[str]:
        query = "MATCH (ptm:PTMSite) "
        where_clauses = []
        if search_string is not None:
            where_clauses.append("ptm.tag CONTAINS $search_string")
        if submission_tag is not None:
            where_clauses.append("EXISTS {(ptm)<-[:QUANTIFIED]-(:Sample)<-[:HAS_SAMPLE]-(:Submission {tag : $submission_tag})}")
        if where_clauses:
            query += "WHERE " + " AND ".join(where_clauses) + " "
        query += "RETURN ptm.tag as tag ORDER BY ptm.tag "
        if limit is not None:
            query += "LIMIT $limit "
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value,
                                       search_string = search_string, submission_tag = submission_tag, limit = limit)
        return [record["tag"] for record in r.records]


    def get(self, tag : str) -> PTMSiteResponseModel:
        query = (
            "MATCH (ptm:PTMSite {tag : $tag})-[:OF_PROTEIN_GROUP]->(pg:ProteinGroup) "
            "OPTIONAL MATCH (ptm)-[:SUPPORTED_BY]->(pre:Precursor) "
            "OPTIONAL MATCH (ptm)-[:OF_MODIFICATION]->(m:Modification:Trait) "
            "WITH ptm, pg, collect(DISTINCT pre.tag) as precursor_tags, m.unimod_id as unimod_id "
            "RETURN ptm.tag as tag, pg.tag as protein_group_tag, ptm.protein_tag as protein_tag, "
            "ptm.position as position, ptm.modification as modification, ptm.residue as residue, "
            "ptm.sequence_window as sequence_window, "
            "precursor_tags, "
            "unimod_id, "
            "EXISTS {(ptm)<-[:QUANTIFIED]-(:Sample)} as quantified "
        )
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.data, tag = tag)
        if not r:
            raise ValueError(f"PTM site with tag {tag} not found.")
        data = dict(r[0])
        data["precursor_tags"] = data.pop("precursor_tags", [])
        data["precursor_count"] = len(data["precursor_tags"])
        return PTMSiteResponseModel(**data)

    def get_precursor_count(self, tag : str) -> int:
        """Returns the number of distinct precursors supporting the PTM site ([:SUPPORTED_BY])."""
        query = (
            "MATCH (ptm:PTMSite {tag : $tag})-[:SUPPORTED_BY]->(pre:Precursor) "
            "RETURN count(DISTINCT pre)"
        )
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value, tag = tag)
        if not isinstance(r, list) or len(r) == 0:
            return 0
        return int(r[0])


    def insert(self, ptm_site : PTMSiteInsertModel) -> bool:
        props = ptm_site.model_dump(exclude_none=True, exclude=["precursor_tags", "value", "score", "site_localization"])
        query = (
            "MERGE (ptm:PTMSite {tag : $props.tag}) "
            "SET ptm.protein_group_tag = $props.protein_group_tag, "
            "ptm.protein_tag = $props.protein_tag, "
            "ptm.position = $props.position, "
            "ptm.modification = $props.modification, "
            "ptm.residue = $props.residue, "
            "ptm.sequence_window = $props.sequence_window, "
            "ptm.created_at = timestamp() "
            "WITH ptm "
            "MATCH (pg:ProteinGroup {tag : $props.protein_group_tag}) "
            "MERGE (ptm)-[r_pg:OF_PROTEIN_GROUP]->(pg) "
            "SET r_pg.created_at = timestamp() "
            "WITH ptm "
            "UNWIND $precursor_tags as precursor_tag "
            "MATCH (pre:Precursor {tag : precursor_tag}) "
            "MERGE (ptm)-[r_sup:SUPPORTED_BY]->(pre) "
            "SET r_sup.created_at = timestamp() "
            "WITH DISTINCT ptm "
            "CALL (ptm) { "
            "    OPTIONAL MATCH (m:Modification:Trait) WHERE m.unimod_id = $unimod_id "
            "    FOREACH (_ IN CASE WHEN $unimod_id IS NOT NULL AND m IS NOT NULL THEN [1] ELSE [] END | "
            "        MERGE (ptm)-[r_of:OF_MODIFICATION]->(m) "
            "        SET r_of.created_at = timestamp()) "
            "    RETURN count(ptm) AS _c "
            "} "
            "RETURN ptm.tag "
        )
        self._driver.execute_query(query, routing_="w", result_transformer_=Result.value,
                                   props = props, precursor_tags = ptm_site.precursor_tags,
                                   unimod_id = ptm_site.unimod_id)
        return True 


    def bulk_insert(self, ptm_sites : List[PTMSiteInsertModel], batch_size : int = 1000, transaction_batch_size : int = 400) -> Dict:
        valid_sites = [s for s in ptm_sites if self._protein_group_exists(s.protein_group_tag)]
        not_found = [s.tag for s in ptm_sites if s not in valid_sites]
        precursor_links_not_created = []
        for s in valid_sites:
            for precursor_tag in s.precursor_tags:
                if not self._precursor_exists(precursor_tag):
                    precursor_links_not_created.append(precursor_tag)
        report = {
            "valid" : len(valid_sites) - 0,
            "not_found" : len(not_found),
            "not_found_tags" : not_found,
            "precursor_links_not_created" : precursor_links_not_created,
            "precursor_links_not_created_count" : len(precursor_links_not_created)
        }
        if len(valid_sites) == 0:
            return report
        sites_data = [s.model_dump(exclude_none=True) for s in valid_sites]
        query = f"""
        CALL () {{
            UNWIND $ptm_sites as site
            MERGE (ptm:PTMSite {{tag: site.tag}})
            SET ptm.protein_group_tag = site.protein_group_tag,
                ptm.protein_tag = site.protein_tag,
                ptm.position = site.position,
                ptm.modification = site.modification,
                ptm.residue = site.residue,
                ptm.sequence_window = site.sequence_window,
                ptm.created_at = timestamp()
            WITH ptm, site
            MATCH (pg:ProteinGroup {{tag: site.protein_group_tag}})
            MERGE (ptm)-[r_pg:OF_PROTEIN_GROUP]->(pg)
            SET r_pg.created_at = timestamp()
            WITH ptm, site
            UNWIND site.precursor_tags as precursor_tag
            MATCH (pre:Precursor {{tag: precursor_tag}})
            MERGE (ptm)-[r_sup:SUPPORTED_BY]->(pre)
            SET r_sup.created_at = timestamp()
            WITH DISTINCT ptm, site
            OPTIONAL MATCH (m:Modification:Trait) WHERE m.unimod_id = site.unimod_id
            FOREACH (_ IN CASE WHEN site.unimod_id IS NOT NULL AND m IS NOT NULL THEN [1] ELSE [] END |
                MERGE (ptm)-[r_of:OF_MODIFICATION]->(m)
                SET r_of.created_at = timestamp())
            RETURN count(ptm) AS created
        }} IN TRANSACTIONS OF {transaction_batch_size} ROWS
        RETURN sum(created) AS total
        """
        total = 0
        with self._driver.session() as session:
            for i in range(0, len(sites_data), batch_size):
                batch = sites_data[i:i+batch_size]
                r = session.run(query, ptm_sites = batch)
                record = r.single()
                if record and record["total"] is not None:
                    total += record["total"]
        report["valid"] = total
        return report


    def is_quantified(self, tag : str) -> bool:
        query = (
            "MATCH (ptm:PTMSite {tag : $tag}) "
            "RETURN EXISTS {(ptm)<-[:QUANTIFIED]-(:Sample)} as quantified "
        )
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value, tag = tag)
        return r.records[0]


    def get_abundance(self, tag : str, submission_tags : List[str] = None) -> pd.DataFrame:
        query = (
            "MATCH (ptm:PTMSite {tag : $tag})<-[r:QUANTIFIED]-(sample:Sample) "
        )
        if submission_tags is not None:
            query += "WHERE EXISTS {(sample)<-[:HAS_SAMPLE]-(:Submission {tag IN $submission_tags})} "
        query += (
            "RETURN sample.tag as sample_tag, r.value as value, r.score as score, "
            "r.site_localization as site_localization "
        )
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.data,
                                       tag = tag, submission_tags = submission_tags)
        return pd.DataFrame(r)


    def insert_quantification_data_from_df(self, submission_tag : str, sample_tag : str, quantification_data : pd.DataFrame) -> int:
        if not all(column in quantification_data.columns for column in ['tag', 'value']):
            raise ValueError("DataFrame must contain 'tag' and 'value' columns.")
        quantification_data = quantification_data.dropna(subset=['tag', 'value'])
        if quantification_data.empty:
            return 0
        if not self._samples.exists(tag=sample_tag):
            raise ValueError(f"Sample with tag {sample_tag} does not exist.")
        sample_tag = self._samples._get_sample_tag(sample_tag, submission_tag)
        if not self._samples.exists(tag=sample_tag):
            raise ValueError(f"Sample with tag {sample_tag} does not exist.")
        query = (
            "MATCH (s:Submission {tag: $submission_tag})-[:HAS_SAMPLE]->(sample:Sample {tag: $sample_tag}) "
            "UNWIND $quantification_data as data "
            "MATCH (ptm:PTMSite {tag: data.tag}) "
            "MERGE (ptm)<-[r:QUANTIFIED]-(sample) "
            "SET r.value = data.value, r.created_at = timestamp(), r.score = data.score, r.site_localization = data.site_localization "
            "RETURN COUNT(r)"
        )
        r = self._driver.execute_query(query,
                                       submission_tag=submission_tag,
                                       sample_tag=sample_tag,
                                       quantification_data=quantification_data.to_dict(orient="records"),
                                       routing_="w",
                                       result_transformer_=Result.value)
        return r[0] if len(r) > 0 else 0


    def has_collapsed_sites(self, submission_tag : str) -> bool:
        """Returns True if the submission has modified precursor quantifications that would
        produce collapsed site level features (a quantified precursor supporting a site
        whose modification it carries via [:CARRIES]). Independent of the uploaded site
        quantification ([:QUANTIFIED] on the site itself)."""
        query = (
            "MATCH (sub:Submission {tag : $submission_tag})-[:HAS_SAMPLE]->(:Sample)-[:QUANTIFIED]->(pre:Precursor) "
            "MATCH (ptm:PTMSite)-[:OF_MODIFICATION]->(m:Modification:Trait) "
            "WHERE (ptm)-[:SUPPORTED_BY]->(pre) AND (pre)-[:CARRIES]->(m) "
            "RETURN count(*) > 0"
        )
        r = self._driver.execute_query(query, routing_="r", submission_tag=submission_tag, result_transformer_=Result.value)
        if not isinstance(r, list) or len(r) == 0:
            return False
        return bool(r[0])

    def collapse(self, submission_tag : str, aggregation : str = "sum", sample_tags : List[str] = None, use_sample_tags : bool = True, unimod_ids : List[int] = None) -> tuple:
        """Collapses the modified precursor quantifications of a submission to site level features.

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

        Returns (long-format DataFrame with 'feature_tag', 'sample_tag', 'sample_index',
        'value', 'protein_group_tag' and 'modification', feature metadata list)."""
        if aggregation not in ("sum", "mean"):
            raise ValueError(f"Unknown aggregation '{aggregation}'. Use 'sum' or 'mean'.")

        single_site_query = (
            "MATCH (sub:Submission {tag : $submission_tag})-[:HAS_SAMPLE]->(sample:Sample)-[q:QUANTIFIED]->(pre:Precursor) "
            "WHERE $sample_tags IS NULL OR sample.tag IN $sample_tags "
            "MATCH (ptm:PTMSite)-[:SUPPORTED_BY]->(pre), (ptm)-[:OF_MODIFICATION]->(m:Modification:Trait) "
            "WHERE (pre)-[:CARRIES]->(m) AND count { (pre)-[:CARRIES]->(m) } = 1 "
            "AND ($unimod_ids IS NULL OR m.unimod_id IN $unimod_ids) "
            "RETURN ptm.tag as feature_tag, ptm.protein_group_tag as protein_group_tag, "
            "ptm.modification as modification, "
            "sample.tag as sample_tag, sample.sample_index as sample_index, "
            "q.value as value, pre.tag as precursor_tag "
        )
        multi_site_query = (
            "MATCH (pre:Precursor)-[:CARRIES]->(m:Modification:Trait) "
            "WHERE $unimod_ids IS NULL OR m.unimod_id IN $unimod_ids "
            "WITH pre, m, count(*) as n_carries "
            "WHERE n_carries > 1 "
            "MATCH (ptm:PTMSite)-[:OF_MODIFICATION]->(m) "
            "WHERE (ptm)-[:SUPPORTED_BY]->(pre) "
            "WITH pre, m, collect(DISTINCT {tag : ptm.tag, position : ptm.position, "
            "protein_tag : ptm.protein_tag, protein_group_tag : ptm.protein_group_tag, "
            "modification : ptm.modification}) as sites "
            "WHERE size(sites) > 1 "
            "MATCH (sub:Submission {tag : $submission_tag})-[:HAS_SAMPLE]->(sample:Sample)-[q:QUANTIFIED]->(pre) "
            "WHERE $sample_tags IS NULL OR sample.tag IN $sample_tags "
            "RETURN pre.tag as precursor_tag, m.value as modification, sites, "
            "sample.tag as sample_tag, sample.sample_index as sample_index, q.value as value "
        )

        single_records = self._driver.execute_query(
            single_site_query,
            routing_="r",
            submission_tag=submission_tag,
            sample_tags=sample_tags,
            unimod_ids=unimod_ids,
            result_transformer_=Result.data,
        )
        multi_records = self._driver.execute_query(
            multi_site_query,
            routing_="r",
            submission_tag=submission_tag,
            sample_tags=sample_tags,
            unimod_ids=unimod_ids,
            result_transformer_=Result.data,
        )

        rows = []
        feature_metadata = {}

        for record in single_records:
            rows.append({
                "feature_tag": record["feature_tag"],
                "sample_tag": record["sample_tag"],
                "sample_index": record["sample_index"],
                "value": record["value"],
            })
            metadata = feature_metadata.setdefault(record["feature_tag"], {
                "feature_tag": record["feature_tag"],
                "kind": "site",
                "maps_to": [record["feature_tag"]],
                "protein_group_tag": record["protein_group_tag"],
                "modification": record["modification"],
                "precursors": set(),
            })
            metadata["precursors"].add(record["precursor_tag"])

        multi_site_groups = {}
        for record in multi_records:
            sites = sorted(record["sites"], key=lambda site: site["position"])
            protein_tag = sites[0]["protein_tag"]
            feature_tag = build_multi_site_feature_tag(
                protein_tag=protein_tag,
                positions=[site["position"] for site in sites],
                modification=sites[0]["modification"],
            )
            multi_site_groups.setdefault(feature_tag, {
                "feature_tag": feature_tag,
                "kind": "multi_site",
                "maps_to": [site["tag"] for site in sites],
                "protein_group_tag": sites[0]["protein_group_tag"],
                "modification": record["modification"],
                "precursors": set(),
            })
            multi_site_groups[feature_tag]["precursors"].add(record["precursor_tag"])
            rows.append({
                "feature_tag": feature_tag,
                "sample_tag": record["sample_tag"],
                "sample_index": record["sample_index"],
                "value": record["value"],
            })

        feature_metadata.update(multi_site_groups)

        if len(rows) == 0:
            return pd.DataFrame(columns=["feature_tag", "sample_tag", "sample_index", "value"]), []

        frame = pd.DataFrame(rows)
        aggregated = frame.groupby(["feature_tag", "sample_tag", "sample_index"], as_index=False)["value"].agg(aggregation)

        metadata = [
            {
                "feature_tag": feature["feature_tag"],
                "kind": feature["kind"],
                "maps_to": feature["maps_to"],
                "protein_group_tag": feature["protein_group_tag"],
                "modification": feature["modification"],
                "precursor_count": len(feature["precursors"]),
            }
            for feature in feature_metadata.values()
        ]
        return aggregated, metadata


    _MULTI_SITE_TAG_PATTERN = MULTI_SITE_TAG_PATTERN

    def get_texts(self, tags : List[str]) -> List[dict]:
        """Resolves display texts for PTM site tags and multi-site feature tags in bulk,
        e.g. 'P12345_473_PHOSPHO' -> 'AKT1 S473 PHOSPHO' and
        'P12345_473+489_PHOSPHO' -> 'AKT1 S473+S489 PHOSPHO'. The text always uses the gene name
        of the site's protein; if no gene name is available the raw tag is returned instead of
        a protein tag. Unknown tags resolve to themselves (kind 'unknown')."""
        from config.models.ptms import PTMSiteTextModel

        def _resolve_site_rows(site_tags : List[str]) -> dict:
            if len(site_tags) == 0:
                return {}
            query = (
                "UNWIND $tags as tag "
                "MATCH (ptm:PTMSite {tag : tag}) "
                "OPTIONAL MATCH (ptm)-[:OF_MODIFICATION]->(m:Modification:Trait) "
                "OPTIONAL MATCH (p:Protein {tag : ptm.protein_tag}) "
                "RETURN ptm.tag as tag, ptm.protein_group_tag as protein_group_tag, "
                "ptm.position as position, ptm.residue as residue, ptm.modification as modification, "
                "m.unimod_id as unimod_id, m.prefix as mod_prefix, p.gene_name as gene_name"
            )
            rows = self._driver.execute_query(query, routing_="r", tags=site_tags, result_transformer_=Result.data)
            return {row["tag"]: row for row in rows}

        requested = list(dict.fromkeys(tags))
        site_rows = _resolve_site_rows(requested)
        results = {}
        missing = [tag for tag in requested if tag not in site_rows]

        # multi-site feature tags: resolve their constituent single sites and combine
        multi_constituents = {}
        for tag in missing:
            match = self._MULTI_SITE_TAG_PATTERN.match(tag)
            if match:
                protein_tag = match.group("protein_tag")
                positions = [int(position) for position in match.group("positions").split("+")]
                modification = match.group("modification")
                multi_constituents[tag] = [f"{protein_tag}_{position}_{modification}" for position in positions]
        constituent_tags = [site_tag for constituents in multi_constituents.values() for site_tag in constituents]
        constituent_rows = _resolve_site_rows(constituent_tags)

        for tag in requested:
            if tag in site_rows:
                row = site_rows[tag]
                gene_name = row.get("gene_name")
                residue = row.get("residue")
                position = row.get("position")
                modification = row.get("modification")
                site_part = f"{residue}{position}" if residue else f"{position}"
                prefix = row.get("mod_prefix")
                if prefix:
                    site_part = f"{prefix}{site_part}"
                if gene_name is None:
                    text = tag
                elif prefix:
                    text = f"{gene_name} {site_part}"
                elif modification:
                    text = f"{gene_name} {site_part} {modification}"
                else:
                    text = f"{gene_name} {site_part}"
                results[tag] = PTMSiteTextModel(
                    tag=tag, kind="site", text=text,
                    gene_name=row.get("gene_name"), protein_group_tag=row.get("protein_group_tag"),
                    position=position, positions=[position] if position is not None else [],
                    residue=residue, modification=modification, unimod_id=row.get("unimod_id"),
                ).model_dump()
            elif tag in multi_constituents:
                constituents = [constituent_rows.get(site_tag) for site_tag in multi_constituents[tag]]
                known = [c for c in constituents if c is not None]
                gene_name = known[0].get("gene_name") if known else None
                if known:
                    known = sorted(known, key=lambda c: c["position"])
                    modification = known[0].get("modification")
                    positions = [c["position"] for c in known]
                    site_parts = [
                        f"{c.get('residue')}{c['position']}" if c.get("residue") else str(c["position"])
                        for c in known
                    ]
                    prefixes = [c.get("mod_prefix") for c in known]
                    if all(prefixes):
                        site_parts = [f"{prefix}{part}" for prefix, part in zip(prefixes, site_parts)]
                    unimod_id = next((c.get("unimod_id") for c in known if c.get("unimod_id") is not None), None)
                else:
                    match = self._MULTI_SITE_TAG_PATTERN.match(tag)
                    modification = match.group("modification")
                    positions = [int(position) for position in match.group("positions").split("+")]
                    site_parts = [str(position) for position in positions]
                    unimod_id = None
                if gene_name is None:
                    text = tag
                elif all(c.get("mod_prefix") for c in known) if known else False:
                    text = f"{gene_name} {'+'.join(site_parts)}"
                else:
                    text = f"{gene_name} {'+'.join(site_parts)} {modification}".strip()
                results[tag] = PTMSiteTextModel(
                    tag=tag, kind="multi_site", text=text,
                    gene_name=gene_name,
                    protein_group_tag=known[0].get("protein_group_tag") if known else None,
                    position=None, positions=positions, residue=None, modification=modification,
                    unimod_id=unimod_id,
                ).model_dump()
            else:
                results[tag] = PTMSiteTextModel(tag=tag, kind="unknown", text=tag).model_dump()

        return [results[tag] for tag in requested]
