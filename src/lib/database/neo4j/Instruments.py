from neo4j import Driver, Result 
from typing import List, Dict, Optional
import pandas as pd 
from datetime import datetime
from services.random_generators import get_random_string
from config.models.instruments import InstrumentStateModel, InstrumentsStateResponseModel, InstrumentStateHistoryModel, InstrumentInfoModel, SampleMeasuringResponseModel
from config.enums.states import SubmissionStatesEnums  

from lib.database.abstract.Instruments import InstrumentsABC
from lib.database.abstract.Instruments import InstrumentStatesABC

import itertools

class Neo4JInstrumentStates(InstrumentStatesABC):
    
    def __init__(self, driver : Driver) -> None:
        self._driver = driver 
    
    def _utils_insert_from_file(self, file_path : str =  "/Users/PParsa/Documents/GitHub/mitocube-backend/resources/maintenance/instrumentstates.txt", *args, **kwargs):
        
        instrument_states = pd.read_csv(file_path, *args, **kwargs)
        if not all(column_name in instrument_states.columns for column_name in ["tag","text","description","color"]):
            raise ValueError("The dataframe does not have all required columns. 'tag','text','description','color'")
        
        instrument_state_models = [InstrumentStateModel(**i) for i in instrument_states.to_dict(orient="records")]
        query = (
            "UNWIND $states as is_props "
            "MERGE (is:InstrumentState {tag : is_props.tag}) "
            "ON CREATE "
            "SET is.description = is_props.description, is.text = is_props.text, is.color = is_props.color, is.created_at = timestamp() "
            "ON MATCH "
            "SET is.description = is_props.description, is.text = is_props.text, is.color = is_props.color, is.modified = timestamp() "
            "RETURN count(is) "
        )
        
        r = self._driver.execute_query(query,routing_="w", states = [i_state.model_dump() for i_state in instrument_state_models])
        print(r,"Instrument States created.")
        
        
    def exists(self, tag : str) -> bool:
        ""
        query = "MATCH (is:InstrumentState {tag : $tag}) RETURN count(is) > 0"
        r = self._driver.execute_query(query, routing_="r", tag = tag, result_transformer_=Result.value)
        return r[0] if isinstance(r[0], bool) else False
        
    def get(self, tag = None) -> InstrumentStateModel:
        ""
        
        query = (
            "MATCH (is:InstrumentState {tag : $tag}) "
            "RETURN {tag : is.tag, text : is.text, description : is.description, color : is.color} "
        )
        r = self._driver.execute_query(query, tag = tag, routing_="r", result_transformer_=Result.value)
        return InstrumentStateModel(**r[0])
        
    def get_instrument_state(self, instrument_tag : str, limit : int = 1) -> List[str]:
        "Returns the state "
            
        query = (
            "MATCH (instrument:Trait {tag : $instrument_tag})<-[:HAS_TRAIT]-(a:Attribute) WHERE EXISTS {(a)-[:PART_OF]->(ag:AttributeGroup {tag : 'instrument'})} "
            "MATCH (instrument)-[r:IN_STATE]-(is:InstrumentState) "
            "RETURN is.tag ORDER BY r.created_at DESC "
        )
        
        if limit is not None:
            query += " LIMIT $limit"
            
        r = self._driver.execute_query(query,instrument_tag = instrument_tag, result_transformer_=Result.value, limit = limit)

        return r
    
    
    def get_state_durations(self, instrument_tag : str = None, state_tag : str = None, timestamp_min : float = None, timestamp_max : float = None, limit : int = None) -> List[InstrumentStateHistoryModel]:
        ""
        query = "MATCH (t:Trait)-[r:IN_STATE]->(state:InstrumentState) "
        if instrument_tag is not None:
            query += "WHERE t.tag = $instrument_tag "
            if timestamp_max is not None or timestamp_min is not None or state_tag is not None:
                query += "AND "
        elif timestamp_max is not None or timestamp_min is not None:
            query += "WHERE "
        elif state_tag is not None:
            query += "WHERE state.tag = $state_tag "
        
        if timestamp_min is not None and timestamp_max is not None:
            query += (      
                "r.created_at >= $timestamp_min AND r.created_at <= $timestamp_max ")
        elif timestamp_min is not None:
            query += (      
            "r.created_at >= $timestamp_min ")
        elif timestamp_max is not None:
            query += (      
            "r.created_at <= $timestamp_max ")

            
        query += "WITH t, state, r.tag as tag, r.created_at AS created ORDER BY created ASC " 
        
        if limit is not None:
            query += " LIMIT $limit "
        
        query += (
            "WITH COLLECT({tag : tag, instrument_tag : t.tag, state : state.tag, created_at : created}) as l  "
            "WITH [idx IN range(0, size(l)-1) |  "
            "       { "
            "           tag : l[idx].tag, "
            "           started_at : l[idx].created_at, "
            "           ended_at : l[idx+1].created_at, "
            "           instrument_tag : l[idx].instrument_tag, "
            "           state_tag : l[idx].state, "
            "           duration : (l[idx+1].created_at-l[idx].created_at) "
            "       }] AS durations "
            "RETURN durations "
        )
        
        r = self._driver.execute_query( query,
                                        instrument_tag=instrument_tag,
                                        state_tag=state_tag,
                                        timestamp_min=timestamp_min,
                                        timestamp_max=timestamp_max,
                                        limit=limit,
                                        routing_="r",
                                        result_transformer_=Result.value
                                    )
        return [InstrumentStateHistoryModel(**ri) for ri in r[0]]
    
    
    def get_fractional_state_durations(self, instrument_tag : str = None, state_tag : str = None, timestamp_min : float = None, timestamp_max : float = None, limit : int = None, end_time : pd.Timestamp = None, time_period : str = 'M') -> pd.DataFrame:
        
        "" 
        
        query = "MATCH (t:Trait)-[r:IN_STATE]->(state:InstrumentState) "
        if instrument_tag is not None:
            query += "WHERE t.tag = $instrument_tag "
            if timestamp_max is not None or timestamp_min is not None or state_tag is not None:
                query += "AND "
        elif timestamp_max is not None or timestamp_min is not None:
            query += "WHERE "
        elif state_tag is not None:
            query += "WHERE state.tag = $state_tag "
                
        if timestamp_min is not None and timestamp_max is not None:
            query += (      
                "r.created_at >= $timestamp_min AND r.created_at <= $timestamp_max ")
        elif timestamp_min is not None:
            query += (      
            "r.created_at >= $timestamp_min ")
        elif timestamp_max is not None:
            query += (      
            "r.created_at <= $timestamp_max ")
            
        query += "RETURN t.tag AS instrument_tag, state.tag AS state_tag,  apoc.date.format(r.created_at, 'ms', 'yyyy-MM-dd HH:mm:ss') AS created_at ORDER BY instrument_tag, created_at "
        if limit is not None:
            query += " LIMIT $limit "
        df = self._driver.execute_query(query, instrument_tag = instrument_tag, limit = limit, routing_= "r", result_transformer_=Result.to_df)
        df = df.sort_values(["instrument_tag", "created_at"])

        # Use now if not provided
        if end_time is None:
            end_time = pd.Timestamp.utcnow().tz_convert('UTC')
            
        df['created_at'] = pd.to_datetime(df['created_at'], utc=True)

        # Sort
        df = df.sort_values(['instrument_tag', 'created_at'])

        # Compute next timestamp per instrument
        df['next_time'] = df.groupby('instrument_tag')['created_at'].shift(-1)

        # Fill last state (or single-state instruments) with current UTC time
        df['next_time'] = df['next_time'].fillna(end_time)

        # Compute duration in seconds
        df['duration'] = (df['next_time'] - df['created_at']).dt.total_seconds()

        # Remove invalid zero-length durations
        df = df[df['duration'] > 0]

        # -----------------------------
        # 4️⃣ Expand durations into monthly buckets
        # -----------------------------
        rows = []

        for _, row in df.iterrows():
            start = row['created_at']
            end = row['next_time']
            current = start

            while current < end:
                # first moment of next month
                month_end = (current.to_period(time_period) + 1).to_timestamp().tz_localize('UTC')
                slice_end = min(end, month_end)
                seconds = (slice_end - current).total_seconds()

                rows.append({
                    'instrument_tag': row['instrument_tag'],
                    'state': row['state_tag'],
                    'year': current.year,
                    'month': current.month,
                    'seconds': seconds
                })

                current = slice_end

        expanded = pd.DataFrame(rows)

        if expanded.empty:
            print("No data after expansion")
            exit()

        # Aggregate per instrument × month × state
        agg = expanded.groupby(['instrument_tag', 'year', 'month', 'state'], as_index=False)['seconds'].sum()

        
        expanded['period'] = pd.PeriodIndex(year=expanded['year'], month=expanded['month'], freq=time_period)

        agg['period'] = pd.PeriodIndex(year=agg['year'], month=agg['month'], freq=time_period)



        # -----------------------------
        # Fill missing months and states
        # -----------------------------
        all_months = pd.period_range(expanded['period'].min(), expanded['period'].max(), freq=time_period)
        instruments = expanded['instrument_tag'].unique()
        states = expanded['state'].unique()

        # Build full grid
        full_index = pd.MultiIndex.from_tuples(
            list(itertools.product(instruments, all_months, states)),
            names=['instrument_tag', 'period', 'state']
        )
        full_df = pd.DataFrame(index=full_index).reset_index()

        # Merge with actual data
        merged = full_df.merge(agg, how='left', 
                            on=['instrument_tag', 'period', 'state'])

        merged['seconds'] = merged['seconds'].fillna(0)

        # -----------------------------
        # Compute fractions per instrument × month
        # -----------------------------
        merged['fraction'] = merged.groupby(['instrument_tag', 'period'])['seconds'].transform(lambda x: x / x.sum())

        # Optional: split period into year/month columns
        merged['year'] = merged['period'].dt.year
        merged['month'] = merged['period'].dt.month
        merged['day'] = merged['period'].dt.day
        merged = merged.drop(columns='period')
        
        print(merged)
        return merged
                

                

    
    def find(self, search_string = None, limit : int = None) -> List[str]:
        
        query = "MATCH (is:InstrumentState)  " 
        
        if search_string is not None:
            query += "WHERE toLower(is.text) CONTAINS toLower($search_string) OR toLower(is.description) CONTAINS toLower($search_string) "
            
        query += "RETURN is.tag "
        
        if limit is not None:
            query += "LIMIT $limit "
            
        r = self._driver.execute_query(query, search_string = search_string, limit = limit, routing_="r", result_transformer_=Result.value) 
        return r 
        


    def insert(self, state):
        return super().insert(state)
    
    
    def set_state(self, tag : str, instrument_tag : str, comment : str = None):
        ""
        
        unique_tag = get_random_string(N = 10)
        
        query = (
            "MATCH (is:InstrumentState {tag : $tag}) "
            "MATCH (instrument:Trait {tag : $instrument_tag})<-[:HAS_TRAIT]-(a:Attribute) WHERE EXISTS {(a)-[:PART_OF]->(ag:AttributeGroup {tag : 'instrument'})} "
            "CREATE (is)<-[r:IN_STATE]-(instrument) "
            "SET r.created_at = timestamp(), r.comment = $comment, r.tag = $r_tag "
        )
        
        self._driver.execute_query(query, routing_="w", tag = tag, instrument_tag = instrument_tag, comment = comment, r_tag = unique_tag)
        

    def get_state_duration_summary(self, instrument_tag: str, timestamp_min: float = None, timestamp_max: float = None) -> List[dict]:
        durations = self.get_state_durations(instrument_tag=instrument_tag, timestamp_min=timestamp_min, timestamp_max=timestamp_max, limit=None)
        totals_ms = {}
        for d in durations:
            totals_ms[d.state_tag] = totals_ms.get(d.state_tag, 0) + (d.duration or 0)

        summary = []
        for state_tag, total_ms in totals_ms.items():
            try:
                state = self.get(tag=state_tag)
            except Exception:
                continue
            total_seconds = total_ms / 1000
            summary.append({
                "state_tag": state_tag,
                "state_text": state.text,
                "state_color": state.color,
                "total_seconds": total_seconds,
                "total_days": round(total_seconds / 86400, 2),
            })
        return summary

    def get_all(self) -> List[InstrumentStateModel]:
        query = (
            "MATCH (is:InstrumentState) "
            "RETURN {tag: is.tag, text: is.text, description: is.description, color: is.color} "
        )
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value)
        return [InstrumentStateModel(**ri) for ri in r]    

class Neo4JInstruments(InstrumentsABC):
    
    def __init__(self, driver : Driver) -> None:
        self._driver = driver 
        
    def get_types(self, limit: int = 50) -> List[dict]:
        """Returns all the instrument type tags with their display text"""
        query = (
            "MATCH (ag:AttributeGroup)<-[:PART_OF]-(a:Attribute) "
            "WHERE ag.tag = 'instrumenttype' "
            "RETURN {tag: a.tag, text: a.text} "
            "LIMIT $limit"
        )
        
        instrument_types = self._driver.execute_query(
            query, 
            routing_="r",
            result_transformer_=Result.value, 
            limit=limit
        )
        
        return instrument_types


    _IS_INSTRUMENT = "EXISTS {(:Attribute)-[:HAS_TRAIT]->(t) WHERE (:AttributeGroup {tag : 'instrument'})<-[:PART_OF]-(:Attribute)-[:HAS_TRAIT]->(t)} "

    def _find_instrument(self, instrument_tag : str) -> Optional[dict]:
        "Returns the instrument Trait node as a dict, or None if it is not an instrument."
        query = (
            "MATCH (t:Trait {tag : $instrument_tag}) "
            "WHERE " + self._IS_INSTRUMENT +
            "RETURN t.tag AS tag, t.text AS text ORDER BY t.tag LIMIT 1"
        )
        r = self._driver.execute_query(query, routing_="r", instrument_tag=instrument_tag, result_transformer_=Result.value)
        return r[0] if len(r) > 0 else None

    def get_info(self, instrument_tag : str) -> Optional[InstrumentInfoModel]:
        """Returns the free text info (e.g. technician, service contract) of an instrument,
        or None if the instrument does not exist."""
        if self._find_instrument(instrument_tag) is None:
            return None
        query = (
            "MATCH (t:Trait {tag : $instrument_tag}) "
            "OPTIONAL MATCH (t)-[:HAS_INFO]->(ii:InstrumentInfo) "
            "RETURN {instrument_tag : t.tag, text : coalesce(ii.text, ''), "
            "       created_at : ii.created_at, created_by : ii.created_by, "
            "       modified_at : ii.modified_at, modified_by : ii.modified_by} "
        )
        r = self._driver.execute_query(query, routing_="r", instrument_tag=instrument_tag, result_transformer_=Result.value)
        return InstrumentInfoModel(**r[0])

    def set_info(self, instrument_tag : str, text : str, user_tag : str) -> InstrumentInfoModel:
        """Creates or updates the info text of the instrument, one InstrumentInfo node per instrument."""
        if self._find_instrument(instrument_tag) is None:
            raise ValueError(f"Instrument '{instrument_tag}' not found.")
        query = (
            "MATCH (t:Trait {tag : $instrument_tag}) "
            "MERGE (ii:InstrumentInfo {instrument_tag : $instrument_tag}) "
            "ON CREATE SET ii.created_at = timestamp(), ii.created_by = $user_tag "
            "SET ii.text = $text, ii.modified_at = timestamp(), ii.modified_by = $user_tag "
            "MERGE (t)-[:HAS_INFO]->(ii) "
            "RETURN {instrument_tag : t.tag, text : ii.text, created_at : ii.created_at, created_by : ii.created_by, "
            "       modified_at : ii.modified_at, modified_by : ii.modified_by} "
        )
        r = self._driver.execute_query(query, routing_="w", instrument_tag=instrument_tag, text=text, user_tag=user_tag,
                                        result_transformer_=Result.value)
        return InstrumentInfoModel(**r[0])

    def get(self, instrument_type: str = None, tags: List[str] = None) -> List[dict]:
        """Returns instruments with tag and text"""
        
        query = (
            "MATCH (ag:AttributeGroup)<-[:PART_OF]-(a:Attribute) WHERE ag.tag = 'instrument' "
        )
        
        if instrument_type is not None:
            query += "AND EXISTS {(:AttributeGroup {tag : 'instrumenttype'})<-[:PART_OF]-(a_type:Attribute)-[:IS_CHILD]->(a) WHERE a_type.tag = $instrument_type} "
        
        query += "MATCH (a)-[:HAS_TRAIT]->(t:Trait) RETURN {tag: t.tag, text: t.text} "

        r = self._driver.execute_query(
            query, 
            routing_="r", 
            result_transformer_=Result.value, 
            instrument_type=instrument_type
        )
        
        return r
        
    # def get_samples_by_instrument(self, tags: List[str]) -> Dict:
    #     ""
        
    #     query = (
    #         "MATCH (av:AttributeValue) "
    #         "WHERE av.tag in $tags "
    #         "MATCH (av)<-[:HAS_ATTRIBUTE_VALUE]-(submission:Submission)-[:HAS_SAMPLE]->(sample:Sample) "
    #         "WHERE EXISTS {(sample)-[:QUANTIFIED]->(:Protein)} "
    #         "RETURN av.tag as instrument_tag, submission.tag as submission_tag, count(sample) as sample_count"
    #     )
        
    #     r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.data, tags=tags)
        
    #     return r 
        
        
    def get_counts_by_instrument_and_attribute(self, attribute_tags : List[str], tags : List[str] = None):
        "" 
        query = (
            "MATCH (instrument:AttributeValue)-[:HAS_VALUE]-(a:Attribute) "
            "WHERE a.tag = 'att_ms' "
        )
        
        if tags is not None:
            query += "AND instrument.tag in $tags "
            
        query += (
            "MATCH (instrument)<-[:HAS_ATTRIBUTE_VALUE]-(submission:Submission) "
            "MATCH (submission)-[:HAS_VALUES_FOR_ATTRIBUTE]->(a2:Attribute)-[:HAS_TRAIT]->(av:Trait) "
            "WHERE a2.tag in $attribute_tags "
            "MATCH (submission)-[:HAS_SAMPLE]->(sample:Sample) "
            "RETURN instrument.tag as instrument_tag, a2.tag as attribute_tag, av.tag as trait_tag, submission.tag as submission_tag, count(sample) as sample_count "
        )
        
        
        r = self._driver.execute_query(query, routing_="r",result_transformer_=Result.data, tags = tags, attribute_tags = attribute_tags)
        
        return r 
    
    def costs(self, instrument_tag  : str = None, timestamp_min : float = None, timestamp_max : float = None) -> float:
        """ Returns sum costs of maintenance events for a specific instrument"""

        query = "MATCH (me:MaintenanceEvent)<-[r:HAS_EVENT]-(t:Trait) "
        if any([instrument_tag is not None, timestamp_min is not None, timestamp_max is not None]):
            query += "WHERE "
            
            if instrument_tag  is not None:
                query += " t.tag = $instrument_tag  AND EXISTS {(ag:AttributeGroup)<-[:PART_OF]-(a:Attribute)-[:HAS_TRAIT]->(t) WHERE ag.tag = 'instrument'} "
            
            if timestamp_min is not None:
                if instrument_tag is not None:
                    query += "AND "
                query += "me.created_at >= $timestamp_min "
            if timestamp_max is not None:
                if instrument_tag is not None or timestamp_min is not None:
                    query += "AND "
                query += "me.created_at <= $timestamp_max "
        
        query += "RETURN sum(me.costs)"
        
        r = self._driver.execute_query(query, 
                                       instrument_tag  = instrument_tag , 
                                       timestamp_max = timestamp_max,
                                       timestamp_min = timestamp_min,
                                       routing_= "r", 
                                       result_transformer_ = Result.value)
        if len(r) == 0: return None # No maintenance events found for instrument tag.
        return r[0]
        
    def get_samples_by_instrument(self, tags: List[str] = None) -> List[dict]:
        """Returns sample counts and latest state per submission, per instrument, via the runlist path."""
        query = "MATCH (inst:Trait) "
        if tags is not None:
            query += "WHERE inst.tag IN $tags "
        query += (
            "MATCH (inst)<-[:MEASURED_BY]-(rl:RunList)-[:HAS_RUN]->(r:Run)-[:MEASURES]->(sample:Sample) "
            "MATCH (rl)<-[:HAS_RUNLIST]-(sub:Submission) "
            "WITH inst, sub, count(DISTINCT sample) AS sample_count "
            "CALL (sub) { "
            "    OPTIONAL MATCH (sub)-[sr:IN_STATE]->(sub_state:State) WHERE sr.created_at IS NOT NULL "
            "    RETURN sub_state.tag AS submission_state "
            "    ORDER BY sr.created_at DESC "
            "    LIMIT 1 "
            "} "
            "RETURN inst.tag AS instrument_tag, sub.tag AS submission_tag, "
            "       sub.title AS submission_title, submission_state, sample_count "
        )
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.data, tags=tags)
        return r

    def get_overview(self, tags: List[str] = None) -> List[dict]:
        query = (
            "MATCH (t:Trait)<-[:HAS_TRAIT]-(a:Attribute) WHERE EXISTS {(a)-[:PART_OF]->(ag:AttributeGroup {tag: 'instrument'})} "
        )
        if tags is not None:
            query += "AND t.tag IN $tags "
        query += (
            "OPTIONAL MATCH (t)-[r:IN_STATE]->(is:InstrumentState) "
            "WITH t, is, r ORDER BY r.created_at DESC "
            "WITH t, head(collect({state: is, created_at: r.created_at})) AS latest "
            "RETURN t.tag AS tag, t.text AS text, "
            "       latest.state.tag AS state_tag, latest.state.text AS state_text, "
            "       latest.state.description AS state_description, latest.state.color AS state_color "
        )
        instruments = self._driver.execute_query(query, routing_="r", result_transformer_=Result.data, tags=tags)

        submissions_by_instrument = {}
        for row in self.get_samples_by_instrument(tags=tags):
            submissions_by_instrument.setdefault(row["instrument_tag"], []).append({
                "submission_tag": row["submission_tag"],
                "submission_title": row["submission_title"],
                "submission_state": row["submission_state"],
                "sample_count": row["sample_count"],
            })

        for inst in instruments:
            subs = submissions_by_instrument.get(inst["tag"], [])
            measuring, queued, past = [], [], []
            for s in subs:
                state = s["submission_state"]
                if state == SubmissionStatesEnums.MEASURING:
                    measuring.append(s)
                elif state in (SubmissionStatesEnums.SUBMITTED, SubmissionStatesEnums.PROCESSED, SubmissionStatesEnums.MEASURING_PAUSED):
                    queued.append(s)
                else:
                    past.append(s)
            inst["submissions_measuring"] = measuring
            inst["submissions_queued"] = queued
            inst["submissions_past"] = past
            inst["sample_count"] = sum(s["sample_count"] for s in subs)

        return instruments
        
    def get_quantification_summary_by_month(self, instrument_tag: str, timestamp_min: float = None, timestamp_max: float = None) -> List[dict]:
        query = (
            "MATCH (inst:Trait {tag: $instrument_tag})<-[:MEASURED_BY]-(rl:RunList)-[:HAS_RUN]->(r:Run)-[:MEASURES]->(sample:Sample) "
            "MATCH (rl)<-[:HAS_RUNLIST]-(sub:Submission) "
            "OPTIONAL MATCH (sample)-[q:QUANTIFIED]->(pg:ProteinGroup) "
        )
        where_clauses = []
        if timestamp_min is not None:
            where_clauses.append("q.created_at >= $timestamp_min")
        if timestamp_max is not None:
            where_clauses.append("q.created_at <= $timestamp_max")
        if where_clauses:
            query += "WHERE " + " AND ".join(where_clauses) + " "
        query += (
            "WITH sub, sample, count(DISTINCT pg) AS protein_count, "
            "     apoc.date.format(q.created_at, 'ms', 'yyyy-MM') AS month "
            "RETURN month, sub.tag AS submission_tag, sub.title AS submission_title, "
            "       sum(protein_count) AS protein_group_count, count(DISTINCT sample) AS sample_count "
        )
        r = self._driver.execute_query(
            query, routing_="r", result_transformer_=Result.data,
            instrument_tag=instrument_tag, timestamp_min=timestamp_min, timestamp_max=timestamp_max
        )


        by_key = {}
        for row in r:
            m = row["month"]
            if m is None:
                continue
            key = (m, row["submission_tag"])
            entry = by_key.setdefault(key, {
                "month": m,
                "submission_tag": row["submission_tag"],
                "submission_title": row["submission_title"],
                "protein_group_count": 0,
                "sample_count": 0,
            })
            entry["protein_group_count"] += row["protein_group_count"] or 0
            entry["sample_count"] += row["sample_count"] or 0

        return sorted(by_key.values(), key=lambda x: (x["month"], x["submission_tag"]))
    

    def get_past_submissions_paginated(self, instrument_tag: str, offset: int = 0, limit: int = 20) -> dict:
        query = (
            "MATCH (inst:Trait {tag: $instrument_tag})<-[:MEASURED_BY]-(rl:RunList)-[:HAS_RUN]->(r:Run)-[:MEASURES]->(sample:Sample) "
            "MATCH (rl)<-[:HAS_RUNLIST]-(sub:Submission) "
            "WITH inst, sub, count(DISTINCT sample) AS sample_count "
            "CALL (sub) { "
            "    OPTIONAL MATCH (sub)-[sr:IN_STATE]->(sub_state:State) WHERE sr.created_at IS NOT NULL "
            "    RETURN sub_state.tag AS submission_state, sr.created_at AS state_created_at "
            "    ORDER BY sr.created_at DESC "
            "    LIMIT 1 "
            "} "
            "WITH sub, sample_count, submission_state, state_created_at "
            "WHERE submission_state IS NULL OR NOT submission_state IN $active_states "
            "RETURN sub.tag AS submission_tag, sub.title AS submission_title, "
            "       submission_state, sample_count, state_created_at "
            "ORDER BY state_created_at DESC "
        )
        r = self._driver.execute_query(
            query, routing_="r", result_transformer_=Result.data,
            instrument_tag=instrument_tag,
            active_states=[SubmissionStatesEnums.SUBMITTED, SubmissionStatesEnums.PROCESSED, SubmissionStatesEnums.MEASURING, SubmissionStatesEnums.MEASURING_PAUSED]
        )
        total = len(r)
        page = r[offset:offset + limit]
        return {"items": page, "total": total, "offset": offset, "limit": limit}


    def get_unique_protein_group_count_by_year(self, instrument_tag: str, year: int) -> int:
        """Count of distinct ProteinGroups quantified on this instrument within a given calendar year."""
        year_start_ms = int(datetime(year, 1, 1).timestamp() * 1000)
        year_end_ms = int(datetime(year + 1, 1, 1).timestamp() * 1000)

        query = (
            "MATCH (inst:Trait {tag: $instrument_tag})<-[:MEASURED_BY]-(rl:RunList)-[:HAS_RUN]->(r:Run)-[:MEASURES]->(sample:Sample) "
            "MATCH (sample)-[q:QUANTIFIED]->(pg:ProteinGroup) "
            "WHERE q.created_at >= $year_start AND q.created_at < $year_end "
            "RETURN count(DISTINCT pg) AS unique_protein_groups "
        )
        r = self._driver.execute_query(
            query, routing_="r", result_transformer_=Result.value,
            instrument_tag=instrument_tag, year_start=year_start_ms, year_end=year_end_ms
        )
        return r[0] if r else 0
    
    def get_measuring_submission_tags(self, instrument_tag: str) -> List[str]:
        """Tags of submissions on this instrument whose latest state is MEASURING."""
        query = (
            "MATCH (inst:Trait {tag: $instrument_tag})<-[:MEASURED_BY]-(rl:RunList)<-[:HAS_RUNLIST]-(sub:Submission) "
            "WITH DISTINCT sub "
            "CALL (sub) { "
            "    MATCH (sub)-[sr:IN_STATE]->(s:State) WHERE sr.created_at IS NOT NULL "
            "    RETURN s.tag AS state ORDER BY sr.created_at DESC LIMIT 1 "
            "} "
            "WITH sub, state WHERE state = $measuring "
            "RETURN sub.tag "
        )
        return self._driver.execute_query(
            query, routing_="r", result_transformer_=Result.value,
            instrument_tag=instrument_tag, measuring=SubmissionStatesEnums.MEASURING,
        )
    
    def pause_measuring_submissions(self, instrument_tag: str) -> List[str]:
        """Set the state of all submissions on this instrument whose latest state is MEASURING to MEASURING_PAUSED, and return their tags."""
        query = (
            "MATCH (inst:Trait {tag: $instrument_tag})<-[:MEASURED_BY]-(rl:RunList)<-[:HAS_RUNLIST]-(sub:Submission) "
            "WITH DISTINCT sub "
            "CALL (sub) { "
            "    MATCH (sub)-[sr:IN_STATE]->(s:State) WHERE sr.created_at IS NOT NULL "
            "    RETURN s.tag AS state ORDER BY sr.created_at DESC LIMIT 1 "
            "} "
            "WITH sub, state WHERE state = $measuring "
            "MATCH (paused:State {tag: $paused}) "
            "CREATE (sub)-[:IN_STATE {created_at: timestamp()}]->(paused) "
            "RETURN sub.tag "
        )
        return self._driver.execute_query(
            query, routing_="w", result_transformer_=Result.value,
            instrument_tag=instrument_tag,
            measuring=SubmissionStatesEnums.MEASURING,
            paused=SubmissionStatesEnums.MEASURING_PAUSED,
        )

    def set_sample_measuring(self, sample_tag : str, instrument_tags : List[str] = None, user_tag : str = None) -> SampleMeasuringResponseModel:
        """Creates or refreshes the LiveMeasurement node of a sample to mark it
        as currently being measured (live data), optionally on the given
        instruments. One LiveMeasurement node per sample; setting it again
        refreshes the updated_at timestamp and the connected instruments."""
        instrument_tags = list(instrument_tags) if instrument_tags else []
        for instrument_tag in instrument_tags:
            if self._find_instrument(instrument_tag) is None:
                raise ValueError(f"Instrument '{instrument_tag}' not found.")
        query = (
            "MATCH (sample:Sample {tag : $sample_tag}) "
            "MERGE (lm:LiveMeasurement {sample_tag : $sample_tag}) "
            "ON CREATE SET lm.created_at = timestamp(), lm.created_by = $user_tag, "
            "                           lm.tag = 'lm_' + $sample_tag "
            "SET lm.sample_tag = $sample_tag, lm.updated_at = timestamp() "
            "MERGE (sample)-[:BEING_MEASURED]->(lm) "
            "WITH lm "
            "OPTIONAL MATCH (lm)-[old:MEASURED_ON]->() "
            "DELETE old "
            "WITH DISTINCT lm "
            "RETURN lm.tag "
        )
        r = self._driver.execute_query(query, routing_="w", result_transformer_=Result.value,
                                        sample_tag=sample_tag, instrument_tags=instrument_tags, user_tag=user_tag)
        if len(r) == 0:
            raise ValueError(f"Sample '{sample_tag}' not found.")
        if len(instrument_tags) > 0:
            query = (
                "MATCH (lm:LiveMeasurement {sample_tag : $sample_tag}) "
                "UNWIND $instrument_tags AS itag "
                "MATCH (inst:Trait {tag : itag}) "
                "MERGE (lm)-[:MEASURED_ON]->(inst) "
                "RETURN count(DISTINCT inst) AS connected "
            )
            r = self._driver.execute_query(query, routing_="w", result_transformer_=Result.value,
                                            sample_tag=sample_tag, instrument_tags=instrument_tags)
            if len(r) == 0 or r[0] < len(set(instrument_tags)):
                raise ValueError("Not all instruments could be connected to the live measurement.")
        measurement = self.get_sample_measuring(sample_tag)
        if measurement is None:
            raise ValueError(f"Live measurement of sample '{sample_tag}' could not be read back.")
        return measurement

    def get_sample_measuring(self, sample_tag : str) -> Optional[SampleMeasuringResponseModel]:
        """Returns the LiveMeasurement of the sample, or None if the sample is
        not marked as being measured."""
        query = (
            "MATCH (lm:LiveMeasurement {sample_tag : $sample_tag})<-[:BEING_MEASURED]-(sample:Sample {tag : $sample_tag}) "
            "OPTIONAL MATCH (lm)-[:MEASURED_ON]->(inst:Trait) "
            "RETURN {tag : lm.tag, sample_tag : lm.sample_tag, instrument_tags : collect(DISTINCT inst.tag), "
            "        created_at : lm.created_at, updated_at : lm.updated_at, created_by : lm.created_by} "
        )
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value, sample_tag=sample_tag)
        return SampleMeasuringResponseModel(**r[0]) if len(r) > 0 else None