from typing import List, Tuple, Literal, Dict
import warnings
from neo4j import Driver, Result
from lib.database.abstract.QC import QCABC
from config.models.performance import QCRunInsertModel, QCRunResponseModel, QCStandardInsertModel, QCStandardUpdateModel, QCStandardResponseModel, QCPrecursorInsertModel, QCPrecursorResponseModel
from services.encryption import create_hierarchical_hash


class Neo4JQC(QCABC):
    
    def __init__(self, driver : Driver) -> None:
        self._driver = driver 


    def exists(self, tag: str) -> bool:
        """
        Checks if a tag is associated with a QC run.
        """
        query = (
            "MATCH (qc:QCRun {tag : $tag}) "
            "RETURN count(qc) > 0 as exists "
        )
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value, tag = tag)
        return r.records[0]


    def count(self, by_instrument: bool = False) -> int | List[Tuple[str,int]]:
        """
        Counts the number of QC runs, optionally grouped by instrument.
        """
        if by_instrument:
            query = (
                "MATCH (qc:QCRun)-[:QUALITY_CHECKED]->(ms:AttributeValue) "
                "RETURN ms.tag as instrument, count(qc) as count "
            )
            r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value)
            return [(record["instrument"], record["count"]) for record in r.records]
        query = (
            "MATCH (qc:QCRun) "
            "RETURN count(qc) as count "
        )
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value)
        return r.records[0]


    def get(self, tags : List[str] = None, instrument_name_tag : str = None, qc_standard_tag : str = None, condition_application_tag : str = None, limit : int = 50) -> List[QCRunResponseModel]:
        """
        Returns the QC runs, optionally filtered by tags, instrument, QC standard and condition application.
        """
        query = "MATCH (qc:QCRun) "
        where = []
        if tags is not None:
            where.append("qc.tag IN $tags")
        if instrument_name_tag is not None:
            where.append("(qc)-[:QUALITY_CHECKED]->(:AttributeValue {tag : $instrument_name_tag})")
        if qc_standard_tag is not None:
            where.append("(qc)-[:USED_STANDARD]->(:QCStandard {tag : $qc_standard_tag})")
        if condition_application_tag is not None:
            where.append("(qc)-[:HAS_APPLICATION]->(:ConditionApplication {tag : $condition_application_tag})")
        if where:
            query += "WHERE " + " AND ".join(where) + " "
        query += (
            "OPTIONAL MATCH (qc)-[:USED_STANDARD]->(std:QCStandard) "
            "RETURN qc{.*, qc_standard_tag : std.tag} as run "
            "ORDER BY qc.tag "
            "LIMIT $limit "
        )
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value,
                                       tags = tags, instrument_name_tag = instrument_name_tag,
                                       qc_standard_tag = qc_standard_tag, condition_application_tag = condition_application_tag, limit = limit)
        runs = []
        for record in r.records:
            run = record["run"]
            run.pop("rt_peptides", None)
            run.pop("group_attr", None)
            run.pop("qc_precursors", None)
            runs.append(QCRunResponseModel.model_construct(**run))
        return runs


    def insert(self, performance_run : QCRunInsertModel) -> bool:
        """
        Adds a new QC run to the database. The run is linked to the instrument it was
        acquired on, the LC parts (via the group attributes) and the QC standard that
        was used to generate it. The condition applications linked to the QC standard
        are copied to the run, additional condition applications can be provided directly.
        The collections (condition applications, attribute values, peptides, precursors)
        are written in separate queries so that empty collections do not skip the
        remaining writes.
        """
        if performance_run.group_attr:
            warnings.warn("group_attr is deprecated, use condition_application_tags instead.", DeprecationWarning, stacklevel=2)
        performance_run_props = performance_run.model_dump(exclude_none=True, exclude=["rt_peptides","group_attr","qc_precursors","condition_application_tags"])
        attribute_values  = [{"tag" : a_tag, "value" : av_tag} for a_tag, av_tags in performance_run.group_attr.items() for av_tag in av_tags]
        condition_applications = list(performance_run.condition_application_tags)
        peptides = [{'tag' : peptide_tag, 'rt' : rt} for peptide_tag, rt in performance_run.rt_peptides.items()]
        precursors = [{'tag' : p.precursor_tag, 'value' : p.value, 'score' : p.score, 'retention_time' : p.retention_time} for p in performance_run.qc_precursors]
        query = (
            "MERGE (qc:QCRun {tag : $performance_run_props.tag}) "
            "SET qc += $performance_run_props "
            "SET qc.created_at = timestamp() "
            "WITH qc "
            "MATCH (a:Attribute {tag: 'att_ms_name'})-[:HAS_VALUE]->(ms_instrument:AttributeValue) "
            "WHERE ms_instrument.tag = $performance_run_props.instrument_name_tag "
            "MERGE (ms_instrument)<-[:QUALITY_CHECKED]-(qc) "
            "WITH qc "
            "MATCH (std:QCStandard {tag : $performance_run_props.qc_standard_tag}) "
            "MERGE (qc)-[:USED_STANDARD]->(std) "
            "WITH qc, std "
            "OPTIONAL MATCH (std)-[:HAS_APPLICATION]->(std_ca:ConditionApplication) "
            "WITH qc, collect(std_ca) AS standard_cas "
            "FOREACH (ca IN standard_cas | MERGE (qc)-[r_std:HAS_APPLICATION]->(ca) SET r_std.created_at = timestamp()) "
        )
        self._driver.execute_query(query, routing_="w", result_transformer_=Result.value,
                                   performance_run_props = performance_run_props)
        if len(condition_applications) > 0:
            query = (
                "MATCH (qc:QCRun {tag : $run_tag}) "
                "UNWIND $condition_applications as ca_tag "
                "MATCH (ca:ConditionApplication {tag : ca_tag}) "
                "MERGE (qc)-[r_app:HAS_APPLICATION]->(ca) "
                "SET r_app.created_at = timestamp() "
            )
            self._driver.execute_query(query, routing_="w", result_transformer_=Result.value,
                                       run_tag = performance_run.tag, condition_applications = condition_applications)
        if len(attribute_values) > 0:
            query = (
                "MATCH (qc:QCRun {tag : $run_tag}) "
                "UNWIND $attribute_values as attribute_value "
                "MATCH (a:Attribute {tag : attribute_value.tag})-[:HAS_VALUE]->(lc_part:AttributeValue {tag : attribute_value.value}) "
                "MERGE (lc_part)<-[r:LC_MS_SYSTEM]-(qc) "
            )
            self._driver.execute_query(query, routing_="w", result_transformer_=Result.value,
                                       run_tag = performance_run.tag, attribute_values = attribute_values)
        if len(peptides) > 0:
            query = (
                "MATCH (qc:QCRun {tag : $run_tag}) "
                "UNWIND $peptides as peptide "
                "MERGE (pep:Peptide {tag : peptide.tag}) "
                "MERGE (pep)<-[r_rt:RT_CHECK]-(qc) "
                "SET r_rt.rt = peptide.rt, r_rt.created_at = timestamp() "
            )
            self._driver.execute_query(query, routing_="w", result_transformer_=Result.value,
                                       run_tag = performance_run.tag, peptides = peptides)
        if len(precursors) > 0:
            query = (
                "MATCH (qc:QCRun {tag : $run_tag}) "
                "UNWIND $precursors as precursor "
                "MATCH (pre:Precursor {tag : precursor.tag}) "
                "MERGE (qc)-[r_pre:QUANTIFIED]->(pre) "
                "SET r_pre.value = precursor.value, r_pre.score = precursor.score, "
                "r_pre.retention_time = precursor.retention_time, r_pre.created_at = timestamp() "
            )
            self._driver.execute_query(query, routing_="w", result_transformer_=Result.value,
                                       run_tag = performance_run.tag, precursors = precursors)
        return True 


    def delete(self, tag: str) -> bool:
        """
        Deletes a QC run and all its relationships.
        """
        query = (
            "MATCH (qc:QCRun {tag : $tag}) "
            "DETACH DELETE qc "
            "RETURN count(qc) as deleted "
        )
        r = self._driver.execute_query(query, routing_="w", result_transformer_=Result.value, tag = tag)
        return r.records[0] > 0


    def update(self, tag: str, performance_run: QCRunInsertModel) -> bool:
        """
        QC runs are immutable, updating is not supported. To change a run, delete it and insert a new one.
        """
        raise NotImplementedError("QC runs are immutable and cannot be updated.")


    def standard_exists(self, tag : str) -> bool:
        """
        Checks if a tag is associated with a QC standard.
        """
        query = (
            "MATCH (std:QCStandard {tag : $tag}) "
            "RETURN count(std) > 0 as exists "
        )
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value, tag = tag)
        return r.records[0]


    def get_standards(self, vendor : str = None) -> List[QCStandardResponseModel]:
        """
        Returns the QC standards, optionally filtered by vendor, including the tags of the
        condition applications linked to each standard.
        """
        query = "MATCH (std:QCStandard) "
        if vendor is not None:
            query += "WHERE std.vendor = $vendor "
        query += (
            "OPTIONAL MATCH (std)-[:HAS_APPLICATION]->(ca:ConditionApplication) "
            "WITH std, collect(ca.tag) AS condition_application_tags "
            "RETURN std {.*, condition_application_tags : condition_application_tags} as standard "
            "ORDER BY std.tag "
        )
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value,
                                       vendor = vendor)
        return [QCStandardResponseModel.model_construct(**record["standard"]) for record in r.records]


    def insert_standard(self, standard : QCStandardInsertModel) -> str:
        """
        Adds a new QC standard to the database. The tag is calculated as a hash of the
        identity fields (name, vendor). Inserting an existing name/vendor combination is
        idempotent and does not overwrite the mutable metadata (description, prefix).
        Returns the tag of the standard.
        """
        tag = create_hierarchical_hash(data = {"name" : standard.name, "vendor" : standard.vendor})
        query = (
            "MERGE (std:QCStandard {tag : $tag}) "
            "ON CREATE SET std += $props "
        )
        self._driver.execute_query(query, routing_="w", result_transformer_=Result.value,
                                   tag = tag, props = standard.model_dump(exclude_none=True))
        return tag


    def update_standard(self, tag : str, standard : QCStandardUpdateModel) -> bool:
        """
        Updates the mutable metadata (description, prefix) of a QC standard. Fields that are
        not provided are left unchanged, fields explicitly set to null are cleared.
        """
        props = standard.model_dump(exclude_unset=True)
        if len(props) == 0:
            return self.standard_exists(tag = tag)
        query = (
            "MATCH (std:QCStandard {tag : $tag}) "
            "SET std += $props "
            "RETURN count(std) as updated "
        )
        r = self._driver.execute_query(query, routing_="w", result_transformer_=Result.value,
                                       tag = tag, props = props)
        return r.records[0] > 0


    def get_standards_of_submission(self, submission_tag : str) -> List[QCStandardResponseModel]:
        """
        Returns the distinct QC standards associated with a submission, both via the QC runs
        of its runlists and via the QC wells (input and output side) of the procedure
        executions its samples were placed in.
        """
        query = (
            "MATCH (sub:Submission {tag : $submission_tag}) "
            "OPTIONAL MATCH (sub)-[:HAS_RUNLIST]->(rl:RunList)-[:HAS_RUN]->(r:Run)-[:USES_STANDARD]->(std_run:QCStandard) "
            "OPTIONAL MATCH (sub)-[:HAS_SAMPLE]->(s:Sample)-[:IN_WELL]->(w:ExecutionWell) "
            "<-[:HAS_WELL]-(e:ModularProcedureExecution)-[:HAS_WELL]->(qcw:ExecutionWell)-[:USES_STANDARD]->(std_well:QCStandard) "
            "WITH collect(DISTINCT std_run) + collect(DISTINCT std_well) AS stds "
            "UNWIND stds AS std "
            "WITH DISTINCT std "
            "OPTIONAL MATCH (std)-[:HAS_APPLICATION]->(ca:ConditionApplication) "
            "WITH std, collect(ca.tag) AS condition_application_tags "
            "RETURN std {.*, condition_application_tags : condition_application_tags} AS standard "
            "ORDER BY std.tag "
        )
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value,
                                       submission_tag = submission_tag)
        return [QCStandardResponseModel.model_construct(**record["standard"]) for record in r.records]


    def set_standard_condition_applications(self, tag : str, condition_application_tags : List[str]) -> bool:
        """
        Replaces the condition applications linked to a QC standard. Condition applications
        linked to QC runs are not affected.
        """
        delete_query = (
            "MATCH (std:QCStandard {tag : $tag})-[r:HAS_APPLICATION]->(:ConditionApplication) "
            "DELETE r "
        )
        self._driver.execute_query(delete_query, routing_="w", result_transformer_=Result.value, tag = tag)
        if len(condition_application_tags) == 0:
            return True
        insert_query = (
            "MATCH (std:QCStandard {tag : $tag}) "
            "UNWIND $condition_application_tags AS ca_tag "
            "MATCH (ca:ConditionApplication {tag : ca_tag}) "
            "MERGE (std)-[:HAS_APPLICATION]->(ca) "
        )
        self._driver.execute_query(insert_query, routing_="w", result_transformer_=Result.value,
                                   tag = tag, condition_application_tags = condition_application_tags)
        return True


    def delete_standard(self, tag : str) -> bool:
        """
        Deletes a QC standard and its condition application links. A standard can only be
        deleted if no QC run is linked to it.
        """
        query = (
            "MATCH (std:QCStandard {tag : $tag}) "
            "WHERE NOT ()-[:USED_STANDARD]->(std) "
            "DETACH DELETE std "
            "RETURN count(std) as deleted "
        )
        r = self._driver.execute_query(query, routing_="w", result_transformer_=Result.value, tag = tag)
        return r.records[0] > 0


    def insert_qc_precursors(self, run_tag : str, precursors : List[QCPrecursorInsertModel]) -> bool:
        """
        Adds the quantified QCPrecursors to a QC run. Only a specific subset of precursors is recorded
        for QC, the full quantification data is not uploaded. Precursors that do not exist in the
        database are skipped.
        """
        if not self.exists(tag = run_tag):
            return False
        precursor_props = [{'tag' : p.precursor_tag, 'value' : p.value, 'score' : p.score, 'retention_time' : p.retention_time} for p in precursors]
        query = (
            "MATCH (qc:QCRun {tag : $run_tag}) "
            "UNWIND $precursors as precursor "
            "MATCH (pre:Precursor {tag : precursor.tag}) "
            "MERGE (qc)-[r:QUANTIFIED]->(pre) "
            "SET r.value = precursor.value, r.score = precursor.score, "
            "r.retention_time = precursor.retention_time, r.created_at = timestamp() "
        )
        self._driver.execute_query(query, routing_="w", result_transformer_=Result.value,
                                   run_tag = run_tag, precursors = precursor_props)
        return True 


    def get_qc_precursors(self, run_tag : str) -> List[QCPrecursorResponseModel]:
        """
        Returns the QCPrecursors that were recorded for a QC run.
        """
        query = (
            "MATCH (qc:QCRun {tag : $run_tag})-[r:QUANTIFIED]->(pre:Precursor) "
            "RETURN pre.tag as precursor_tag, r.value as value, r.score as score, r.retention_time as retention_time "
            "ORDER BY pre.tag "
        )
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value, run_tag = run_tag)
        return [QCPrecursorResponseModel(**dict(record)) for record in r.records]

    def get_rt_drift(self, precursor_tag : str, instrument_name_tag : str = None, qc_standard_tag : str = None,
                     condition_application_tag : str = None, start : int = None, end : int = None) -> List[Dict]:
        """
        Returns the retention time drift of a QCPrecursor over QC runs, i.e. the observed
        retention time per run ordered by the run creation time. Optionally filtered by
        instrument, QC standard, condition application and a time frame.
        """
        query = "MATCH (qc:QCRun)-[r:QUANTIFIED]->(pre:Precursor {tag : $precursor_tag}) "
        where = []
        if instrument_name_tag is not None:
            where.append("(qc)-[:QUALITY_CHECKED]->(:AttributeValue {tag : $instrument_name_tag})")
        if qc_standard_tag is not None:
            where.append("(qc)-[:USED_STANDARD]->(:QCStandard {tag : $qc_standard_tag})")
        if condition_application_tag is not None:
            where.append("(qc)-[:HAS_APPLICATION]->(:ConditionApplication {tag : $condition_application_tag})")
        if start is not None:
            where.append("qc.created_at >= $start")
        if end is not None:
            where.append("qc.created_at < $end")
        if where:
            query += "WHERE " + " AND ".join(where) + " "
        query += (
            "RETURN qc.tag as run_tag, qc.created_at as created_at, r.retention_time as retention_time "
            "ORDER BY qc.created_at "
        )
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value,
                                       precursor_tag = precursor_tag, instrument_name_tag = instrument_name_tag,
                                       qc_standard_tag = qc_standard_tag, condition_application_tag = condition_application_tag,
                                       start = start, end = end)
        return [dict(record) for record in r.records]
