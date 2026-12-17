from typing import List, Dict
from neo4j import Driver, Result
import itertools
import pandas as pd 
import numpy as np 
from lib.database.abstract.Proteomes import ProteomesABC
from config.settings.proteomes.annotations import UniprotAnnotationSettings
from config.settings.proteomes.control_proteomes import get_control_proteome_settings

from lib.database.abstract.Features import FeaturesABC
from services.annotations.uniprot import download_proteome_annotations
from config.models.feature import FeatureNeoModel
from config.models.calculations.quantile import QuantileModel


class Neo4JProteomes(ProteomesABC):
     
    def __init__(self, driver : Driver, features : FeaturesABC) -> None:
        ""
        self._driver = driver    
        self._features = features 
        self._ensure_constraints()
        
    def _ensure_constraints(self) -> None:
        """Creates the unique constraint backing the Sequence MERGE of the proteome
        insert. Protein.tag and Proteome.tag (via Trait.tag) already have indexes;
        Sequence does not, so without the constraint the MERGE cannot use an index
        seek and scans all Sequence nodes comparing full amino acid strings for
        every row of every batch - which makes proteome inserts orders of
        magnitude slower as the database grows. The MERGE and the constraint key
        on (hash, version) with the hash computed via apoc.util.md5, because
        indexes skip values above the key size limit so very long sequences
        (e.g. titin) would not be covered by a content-based index. Existing
        Sequence nodes without a hash are backfilled once at startup. A failure
        is printed but does not block the startup."""
        try:
            self._driver.execute_query(
                "MATCH (s:Sequence) WHERE s.hash IS NULL AND s.content IS NOT NULL "
                "SET s.hash = apoc.util.md5([s.content]) "
            )
        except Exception as e:
            print(f"Could not backfill the sequence hashes for proteome inserts ({e}). Inserts will be slow until it succeeded.")
        try:
            self._driver.execute_query(
                "CREATE CONSTRAINT sequence_hash_version_unique IF NOT EXISTS "
                "FOR (s:Sequence) REQUIRE (s.hash, s.version) IS UNIQUE "
            )
        except Exception as e:
            print(f"Could not create the sequence constraint for proteome inserts ({e}). Inserts will be slow until it exists.")
                
    def add_proteome_details(self, proteome_tag : str, proteome_info : Dict):
        ""
        #trim proteome_info 
        for attr in ["reference","genomeAssembly","dbReference","component",'annotationScore','scores','redundantProteome','relatedReferenceProteome','relatedProteome']:
            if attr in proteome_info:
                del proteome_info[attr]
        #Neo4j can only store primitive values or arrays thereof. The Uniprot
        #proteomes API returns nested maps (e.g. relatedReferenceProteome) for some
        #organisms which cannot be stored as node properties - keep only primitive values.
        proteome_info = {key : value for key, value in proteome_info.items() if isinstance(value, (str, int, float, bool)) or (isinstance(value, list) and all(isinstance(item, (str, int, float, bool)) for item in value))}
        if "name" in proteome_info and "description" in proteome_info:
            proteome_info["text"] = proteome_info["name"]
            proteome_info["s"] = f"{proteome_tag} {proteome_info['description']} {proteome_info['name']}".lower()
                
        query = (
            "MERGE (proteome:Proteome:Trait {tag : $proteome_tag}) "
            "ON CREATE "
            "SET proteome.created_at = timestamp(), proteome.active = true, proteome.is_custom = false "
            "ON MATCH "
            "SET proteome.modified_at = timestamp() "
            "WITH proteome "
            "SET proteome += $proteome_info "
            "WITH proteome "
            "MATCH (a:Attribute {tag : 'att_proteome'}) "
            "MERGE (proteome)<-[:HAS_TRAIT]-(a) "
        ) 
        
        self._driver.execute_query(query, proteome_tag = proteome_tag, proteome_info = proteome_info)

        self.set_updating(tag=proteome_tag, updating=True)
        return True
    
    
    def set_updating(self, tag : str, updating : bool = True) -> bool:
        """Sets the updating status of a proteome.

        Parameters
        ----------
        tag : str
            The tag of the proteome.
        updating : bool, optional
            The updating status to set, by default True

        Returns
        -------
        bool
            Indicates if the operation was successful.
        """
        
        query = (
            "MATCH (prot:Proteome {tag : $tag}) "
            "SET prot.updating = $updating, prot.modified_at = timestamp(), "
            "prot.n_total = CASE WHEN $updating THEN prot.n_total ELSE null END, "
            "prot.n_inserted = CASE WHEN $updating THEN prot.n_inserted ELSE null END "
        )   
        try:
            self._driver.execute_query(query_=query, routing_="w", tag=tag, updating=updating)
            return True
        except Exception as e:
            print(e)
            return False
    
        
    def count(self) -> int:
        query = (
            "MATCH (prot:Proteome) "
            "RETURN count(prot) "
        )
        r = self._driver.execute_query(query_=query,routing_="r",result_transformer_=Result.value)
        if len(r) == 0: return 0
        return r[0]
    
    def correlate_features(self, tag : str, cutoff : float = 0.5, min_data_points : int = 20, chunk_size : int = 20000):
        "Correlates each feautre."
        feature_tags = self.get_feature_tags(tag=tag)[0:40000]
        is_quantified_tags = self._features.is_quantified(tags = feature_tags)
        tags =  is_quantified_tags.loc[is_quantified_tags.loc[:,"quant_samples"].values > min_data_points,"tag"].values # self.get_feature_tags(tag=tag)['Q8TBN0','Q9HCD6']
        #get pairwise combinations 
        #combinations = list(itertools.permutations(tags,2))
        idx = np.stack(np.triu_indices(len(tags), k=1), axis=-1)
        combinations = tags[idx]
        query = (
            "UNWIND $combinations as combs "
            "MATCH (p1:Protein {tag : combs[0]})<-[rp1:QUANTIFIED]-(s:Sample)-[rp2:QUANTIFIED]->(p:Protein {tag : combs[1]}) "
            "WITH collect(rp2.value) as x, collect(rp1.value) as y, combs "
            "WITH apoc.coll.zip(x, y) AS pairs, apoc.coll.avg(x) AS meanX, apoc.coll.avg(y) AS meanY, x ,y, combs "
            "WHERE size(x) > $min_data_points AND size(y) > $min_data_points "
            "WITH "
            "   [p IN pairs | (p[0] - meanX) * (p[1] - meanY)] AS products, "
            "   [v IN x | (v - meanX)^2] AS xSquaredDiffs, "
            "   [v IN y | (v - meanY)^2] AS ySquaredDiffs, combs, size(pairs) as N "
            "WITH "
            "    apoc.coll.sum(products) / "
            "   (SQRT(apoc.coll.sum(xSquaredDiffs)) * SQRT(apoc.coll.sum(ySquaredDiffs))) AS pearson, combs, N "
            "MATCH (p1:Protein {tag : combs[0]}), ((p2:Protein {tag : combs[1]})) "
            "WHERE pearson > $r_thresh "
            "MERGE (p1)-[rp:CORRELATES_WITH]->(p2) "
            "SET rp.r = pearson, rp.created_at = timestamp(), rp.t =  pearson * SQRT(N-2) / SQRT(1-pearson^2), rp.N = N  "
            "RETURN count(rp) as count"
            )
        print(f"Starting to correlate all quantified features {len(tags)} of a proteome to each other. This is a very time consuming function and will take likely a couple of hours.")
        chunks = np.array_split(combinations, int(len(combinations)/chunk_size))   
        print(f"Data will be processing {len(combinations)} combinations in {len(chunks)} chunks (chunk_size: {chunk_size}).")    
        N = 0               
        for n,chunk in enumerate(chunks):
            r = self._driver.execute_query(query, combinations=chunk, result_transformer_=Result.value, r_thresh = cutoff, min_data_points = min_data_points)
            print("Chunk", n, r)
            N += r[0] #add number of created correlation relationshos 
        print(f"Correlation calculations done. {N} correlation relationships were added.")
    
    def delete(self, tag: str) -> bool:

        query = (
            "MATCH (prot:Proteome {tag : $proteome_tag}) "
            "SET prot.active = false, prot.modified_at = timestamp() "
            )
        try:
            self._driver.execute_query(query_=query,routing_="w")
            return True
        except Exception as e:
            print(e)
            return False 
        
    
    def exists(self, tag: str) -> bool:
        """Check if a proteome with the given tag exists.   
        Parameters
        ----------
        tag : str
            The proteome tag to check for existence.

        Returns
        -------
        bool
            True if the proteome exists, False otherwise.
        """
        
        query = (
            "MATCH (prot:Proteome {tag : $tag}) "
            "RETURN count(prot) > 0 as exists"
        )
        
        r = self._driver.execute_query(query_=query, routing_="r", result_transformer_=Result.value, tag=tag)
        
        return r[0] if len(r) > 0 else False

    
    def find_features(self, query: str, proteome_tags: str | List[str] = None, limit: int = 10) -> List:
        ""
        if proteome_tags is None:
            cypher_query = (
                "MATCH (p:Protein) "
                "WHERE p.s CONTAINS $query_string "
                "RETURN collect(properties(p))[0..$limit] " 
            )
            
        else:
            if isinstance(proteome_tags,str):
                proteome_tags = [proteome_tags]
            
            proteome_tags_exist = self.exist(tags=proteome_tags)
            if not proteome_tags_exist: raise ValueError("Not all of the given proteome tags exist.")
            
            cypher_query = (
                "MATCH (p:Protein) "
                "WHERE p.s CONTAINS $query_string AND p.proteome_tag in $proteome_tags "
                "RETURN collect(properties(p))[0..$limit] " 
            )
        try:
            r = self._driver.execute_query(cypher_query, 
                                        database_="neo4j", 
                                        routing_="r", 
                                        result_transformer_= Result.value,
                                        query_string = query.lower(),
                                        proteome_tags = proteome_tags,
                                        limit = limit)
        except Exception as e:
            print("Query finding resulted in an error " + str(e))
            return []
        return [FeatureNeoModel(**f) for f in r[0]]
               
        
    def find(self, search_string: str = None, limit: int = None) -> List[str]:
        """Finds proteome tags that match the search string. 
        Parameters
        ----------
        search_string : str, optional
            The search string to look for in the proteome tags., by default None
        limit : int, optional
            The maximum number of proteome tags to return., by default None
            
        Returns
        -------
        List[str]
            A list of matching proteome tags.
        """
        
        query = "MATCH (p:Proteome) "

        if search_string is not None and len(search_string) > 0:
            query += "WHERE p.s CONTAINS $search_string "
        query += "RETURN p.tag " 
        
        if limit is not None:
            query += f" LIMIT $limit "
        
        r = self._driver.execute_query(query, 
                                       database_="neo4j", 
                                       routing_="r", 
                                       result_transformer_= Result.value,
                                       query_string = query.lower(),
                                       limit = limit)
        return r
    
    def get(self, tag : str) -> Dict:
        ""
        
        if not self.exists(tag=tag):
            raise ValueError(f"Proteome with tag {tag} does not exist.")
        
        query = (
            "MATCH (proteome:Proteome {tag : $tag}) "
            "RETURN properties(proteome) "
        )
        
        r = self._driver.execute_query(query,routing_="r",database_="neo4j", result_transformer_= Result.value)
        return r[0] if len(r) > 0 else None

    def get_proteome_by_protein_tag(self, protein_tag : str) -> str:
        "Returns the proteome tag associated with a given protein tag."
        query = (
            "MATCH (p:Protein {tag : $protein_tag})-[:IN_PROTEOME]->(proteome:Proteome) "
            "RETURN proteome.tag as proteome_tag "
        )
        r = self._driver.execute_query(query,routing_="r",database_="neo4j", result_transformer_= Result.value, protein_tag=protein_tag)
        return r[0] if len(r) > 0 else None

    def get_created_at(self, tag : str) -> float:
        "Returns the created_at timestamp of a proteome."
        query = (
            "MATCH (proteome:Proteome {tag : $tag}) "
            "RETURN proteome.created_at "
        )
        r = self._driver.execute_query(query,routing_="r",result_transformer_=Result.value, tag=tag)
        if len(r) == 0: return 0.0
        return r[0]


    def get_text(self, tag : str) -> str:
        "Returns the text field of a proteome."
        query = (
            "MATCH (proteome:Proteome {tag : $tag}) "
            "RETURN proteome.text "
        )
        r = self._driver.execute_query(query,routing_="r",result_transformer_=Result.value, tag=tag)
        if len(r) == 0: return ""
        return r[0]
        

    def get_protein_count(self, tag : str) -> int:
        "Returns the number of proteins associated with a proteome."
        query = (
            "MATCH (proteome:Proteome {tag : $tag}) "
            "MATCH (proteome)<-[:IN_PROTEOME]-(p:Protein) "
            "RETURN count(p) "
        )
        
        r = self._driver.execute_query(query_=query,routing_="r",result_transformer_=Result.value, tag=tag)
        if len(r) == 0: return 0
        return r[0]
    
    def is_reviewed(self, tag : str) -> bool:
        "Returns if the proteome is reviewed. This is a field that is set when importing Uniprot proteomes and indicates if the proteome is reviewed in Uniprot."
        query = (
            "MATCH (proteome:Proteome {tag : $tag}) "
            "RETURN proteome.reviewed "
        )
        r = self._driver.execute_query(query_=query,routing_="r",result_transformer_=Result.value, tag=tag)
        if len(r) == 0: return False
        return r[0] if r[0] is not None else False
    

    def get_proteins(self, tag : str, limit : int = None) -> List[str]:
        "Returns the protein tags associated with a proteome."
        query = (
            "MATCH (t:Trait|Proteome {tag : $tag}) "
            "MATCH (t)<-[r:IN_PROTEOME]-(p:Protein) "
            "RETURN collect(p.tag)[..$limit] "
        )
        r = self._driver.execute_query(query_=query,routing_="r",tag=tag, limit=limit, result_transformer_=Result.value)
        return r[0]
    
    def get_feature_abundance_dist(self, tag : str) -> QuantileModel:
        """
        Get the abundance distribution of features for a specific proteome.
        """
        query = (
            "MATCH (prot:Proteome {tag : $tag}) "
            "MATCH (prot)<-[:IN_PROTEOME]-(p:Protein)<-[r:QUANTIFIED]-(s:Sample) "
            "RETURN apoc.agg.percentiles(r.value, [0,0.25,0.5,0.75,1.0]) as quantiles, count(r) as N "
        )
        
        r = self._driver.execute_query(query,routing_="r",result_transformer_=Result.data, tag = tag)
        if len(r) == 0: return None
        qs = r[0]["quantiles"]
        N = r[0]["N"]
        return QuantileModel(min = qs[0], q25 = qs[1], m = qs[2], q75 = qs[3], max = qs[4], N = N)

    def is_updating(self, tag : str) -> bool:
        """Returns if the proteome is currently updating

        Parameters
        ----------
        tag : str
            The tag of the proteome.
           

        Returns
        -------
        bool
            Indicates if the proteome is currently updating.
        """
        
        query = (
            "MATCH (prot:Proteome {tag : $tag}) "
            "RETURN prot.updating as updating"
        )   
        
        r = self._driver.execute_query(query_=query, routing_="r", result_transformer_=Result.value, tag=tag)
        
        return r[0] if len(r) > 0 else False

    def insert_uniprot_proteome(self, proteome_tags : List[str] = ["UP000005640"], reviewed : bool = True, one_per_gene : bool = False, user_tag : str = None) -> int: #:#"):#"file:///UP000005640.txt"):#
        "Inserts proteins from a uniort proteome into the database. Returns the number of proteins added."
        settings = UniprotAnnotationSettings()
        uniprotKB_URL = settings.uniprotKBAPI_URL
        N = 0 
        for proteome_tag in proteome_tags:
            if self.exists(tag=proteome_tag) and self.is_updating(tag=proteome_tag):
                raise ValueError(f"The proteome with tag {proteome_tag} is currently updating. Please try again later.")
            try:
                N += download_proteome_annotations(uniprotKB_URL,
                                                proteome_tags= [proteome_tag],
                                                chunc_callback=self.handle_uniprot_chunc, 
                                                add_proteome_callback=self.add_proteome_details, 
                                                reviewed = reviewed,
                                                one_per_gene = one_per_gene,
                                                user_tag = user_tag)
            except Exception as e:
                self.set_updating(tag=proteome_tag, updating=False)
                raise e
            finally:
                self.set_updating(tag=proteome_tag, updating=False)
        return N 
        
    def handle_uniprot_chunc(self,data : pd.DataFrame, proteome_tag : str, user_tag : str = None):
        """Data from the Uniprot API are returned in several pages covering
        500 entries. This function handles the chuncks and inserts the entries into the database. 
        

        Parameters
        ----------
        data : pd.DataFrame
            _description_
        proteome_tag : str
            _description_
        user_tag : str, optional
            The user that added the proteome identified by its tag, by default None
        """
        self.insert_proteome_from_dataframe(data,proteome_tag,user_tag=user_tag)

    
    def is_one_per_gene(self, tag : str) -> bool:
        """Returns if the proteome was imported with one sequence per gene (the
        gene-centric canonical entries) instead of all UniprotKB entries of the
        proteome (which include isoforms)."""
        query = (
            "MATCH (proteome:Proteome {tag : $tag}) "
            "RETURN coalesce(proteome.one_per_gene, false) "
        )
        r = self._driver.execute_query(query_=query, routing_="r", result_transformer_=Result.value, tag=tag)
        if len(r) == 0: return False
        return bool(r[0])

    def insert_proteome_from_dataframe(self, data : pd.DataFrame, proteome_tag : str = "UP000005640", user_tag : str = None, batch_size : int = 1000): 
        """Insert data from a Uniprot reference proteome to the database. 

        Parameters
        ----------
        data : pd.DataFrame
            The protein data with the following headers. The headers are required and the names match the Uniprot API:
            
                - Length (int) : The number of amino acids
                - Gene names (str) : All gene names associated with the protein
                - Gene Names (primary) (str)
                - Protein Names (str) - The associated protein name 
                - Entry (str) : The Uniprot ID 
                - Sequence (str) : The protein sequence.
                
        proteome_tag : str, optional
            The Uniprot reference proteome ID, by default "UP000005640" (Human)
        user_tag : str, optional
            The tag associated with a user, by default None
        """


        data["Reviewed"].eq("reviewed").astype(bool)
        if any(column_name not in data.columns for column_name in ["Length","Gene Names","Entry","Sequence","Protein names","Gene Names (primary)","Sequence version","Reviewed"]):
            raise ValueError('Column names incomplete. Must have ["Length","Gene Names","Entry","Sequence","Protein names","Gene Names (primary)","Sequence version","Reviewed"]')
        
        query = (
            # "MERGE (proteome:Proteome {tag : $proteome_attribute_tag}) "
            # "ON CREATE "
            # "SET proteome.created_at = timestamp(), proteome.user_tag = $user_tag "
            # "ON MATCH "
            # "SET proteome.modified_at = timestamp(), proteome.user_tag = $user_tag "
            # "WITH proteome "
            # "UNWIND $uniprot_features as row "
            # "MERGE (protein:Protein {tag : row.Entry}) "
            # "ON CREATE "
            # "   SET protein += {aa_length : row.Length, reviewed : row.`Reviewed`, gene_name : row.`Gene Names (primary)`, gene_names : row.`Gene Names`, protein_name : row.`Protein names`, created_at : timestamp(), proteome_tag : $proteome_tag, s : toLower(row.`Gene Names`)+' '+toLower(row.Entry)+' '+toLower(row.`Protein names`), viewed : 0} "
            # "ON MATCH "
            # "   SET protein.gene_names = row.`Gene Names`, protein.reviewed = row.`Reviewed`, protein.protein_name = row.`Protein names`, protein.gene_name = row.`Gene Names (primary)`, protein.aa_length = row.Length, protein.proteome_tag = $proteome_tag "
            # "WITH protein, proteome, row "
            # "MERGE (protein)-[r:IN_PROTEOME]->(proteome) "
            # "MERGE (sequence:Sequence {content : row.Sequence, version : row.`Sequence version`}) "
            # "MERGE (protein)-[:HAS_SEQUENCE]-(sequence) "
            "MERGE (proteome:Proteome {tag: $proteome_attribute_tag}) "
            "ON CREATE SET "
            "    proteome.created_at = timestamp(), "
            "    proteome.user_tag = $user_tag "
            "ON MATCH SET "
            "    proteome.modified_at = timestamp(), "
            "    proteome.user_tag = $user_tag "

            "WITH proteome "
            "UNWIND $uniprot_features AS row "

            "MERGE (protein:Protein {tag: row.Entry}) "
            "ON CREATE SET "
            "    protein.created_at = timestamp(), "
            "    protein.viewed = 0 "

            "SET "
            "    protein.aa_length = row.Length, "
            "    protein.reviewed = row.`Reviewed`, "
            "    protein.gene_name = row.`Gene Names (primary)`, "
            "    protein.gene_names = row.`Gene Names`, "
            "    protein.protein_name = row.`Protein names`, "
            "    protein.proteome_tag = $proteome_tag, "
            "    protein.s = toLower(row.`Gene Names`)+' '+toLower(row.Entry)+' '+toLower(row.`Protein names`) "

            "MERGE (protein)-[:IN_PROTEOME]->(proteome) "

            "WITH protein, row "

            "MERGE (sequence:Sequence { "
            "    hash: apoc.util.md5([row.Sequence]), "
            "    version: row.`Sequence version` "
            "}) "
            "ON CREATE SET "
            "    sequence.content = row.Sequence "
            
            "MERGE (protein)-[:HAS_SEQUENCE]->(sequence) "
            
        )
        #The insert is performed in batches instead of a single transaction: the
        #entries include the full amino acid sequences so large proteomes exceed
        #a practical single-transaction payload and hold write locks for the
        #whole duration. MERGE is idempotent so batched upserts are safe.
        #The progress is reported on the proteome node so the frontend can show
        #how many entries have been inserted (the insert dominates the runtime
        #compared to the Uniprot download).
        self.set_insert_progress(tag=proteome_tag, n_total=len(data), n_inserted=0)
        for batch_start in range(0, len(data), batch_size):
            batch = data.iloc[batch_start : batch_start + batch_size]
            self._driver.execute_query(query, 
                                   proteome_attribute_tag = proteome_tag, 
                                   uniprot_features = batch.to_dict(orient="records"), 
                                   proteome_tag = proteome_tag,
                                   user_tag = user_tag,
                                   routing_="w",
                                   database_="neo4j")
            self.set_insert_progress(tag=proteome_tag, n_inserted=min(batch_start + batch_size, len(data)))
    
    def set_insert_progress(self, tag : str, n_total : int|None = None, n_inserted : int|None = None) -> bool:
        """Stores the progress of an ongoing proteome insert on the proteome node
        so it can be polled by the frontend while the update is running.

        Parameters
        ----------
        tag : str
            The tag of the proteome.
        n_total : int, optional
            The total number of entries to be inserted, by default None (unchanged).
        n_inserted : int, optional
            The number of entries inserted so far, by default None (unchanged).

        Returns
        -------
        bool
            Indicates if the progress was written.
        """
        sets = []
        if n_total is not None:
            sets.append("proteome.n_total = $n_total")
        if n_inserted is not None:
            sets.append("proteome.n_inserted = $n_inserted")
        if len(sets) == 0:
            return False
        query = (
            "MATCH (proteome:Proteome {tag : $tag}) "
            "SET " + ", ".join(sets) + " "
        )
        self._driver.execute_query(query, tag=tag, n_total=n_total, n_inserted=n_inserted, routing_="w", database_="neo4j")
        return True

    def get_update_progress(self, tag : str) -> Dict:
        """Returns the updating state and the insert progress of the proteome.

        Parameters
        ----------
        tag : str
            The tag of the proteome.

        Returns
        -------
        Dict
            The updating flag and the insert progress (n_total, n_inserted).
        """
        query = (
            "MATCH (proteome:Proteome {tag : $tag}) "
            "RETURN {updating : proteome.updating, n_total : proteome.n_total, n_inserted : proteome.n_inserted} "
        )
        r = self._driver.execute_query(query_=query, routing_="r", database_="neo4j", result_transformer_=Result.value, tag=tag)
        if len(r) == 0:
            return {"updating" : False, "n_total" : None, "n_inserted" : None}
        progress = r[0] if r[0] is not None else {}
        return {"updating" : bool(progress.get("updating")), "n_total" : progress.get("n_total"), "n_inserted" : progress.get("n_inserted")}
        

    def is_custom(self, tag : str) -> bool:
        """Checks if the given proteome is a custom proteome (e.g. the control proteome).
        Custom proteomes can be extended by manually inserted protein entries.
        Non-custom proteomes (e.g. Uniprot reference proteomes) must not be modified manually.

        Parameters
        ----------
        tag : str
            The tag of the proteome.

        Returns
        -------
        bool
            Indicates if the proteome is a custom proteome.
        """
        if not self.exists(tag=tag):
            return False
        if tag in get_control_proteome_settings().custom_proteome_tags:
            return True
        query = (
            "MATCH (proteome:Proteome {tag : $tag}) "
            "RETURN coalesce(proteome.is_custom, false) "
        )
        r = self._driver.execute_query(query_=query, routing_="r", result_transformer_=Result.value, tag=tag)
        return r[0] if len(r) > 0 and r[0] is not None else False

    def insert_custom_protein(self, proteome_tag : str, tag : str, gene_name : str, protein_name : str, sequence : str|None = None, user_tag : str = None) -> bool:
        """Inserts a manually defined protein entry (e.g. an artificial antibody)
        into a custom proteome (e.g. the control proteome). If a sequence is given,
        the sequence information is added as well. Entries belonging to non-custom
        (e.g. Uniprot) proteomes are not modified.

        Parameters
        ----------
        proteome_tag : str
            The tag of the custom proteome.
        tag : str
            The tag of the protein entry.
        gene_name : str
            The gene name of the protein.
        protein_name : str
            The protein name of the protein.
        sequence : str, optional
            The amino acid sequence, by default None
        user_tag : str, optional
            The tag of the user that inserted the protein, by default None

        Returns
        -------
        bool
            Indicates if the insertion was successful.
        """
        if not self.exists(tag=proteome_tag):
            raise ValueError(f"Proteome with tag {proteome_tag} does not exist.")
        if not self.is_custom(tag=proteome_tag):
            raise ValueError(f"Proteome with tag {proteome_tag} is not a custom proteome. Only custom proteomes (e.g. the control proteome) can be extended with manual protein entries.")
        
        existing_proteome_tag = self.get_proteome_by_protein_tag(protein_tag=tag)
        if existing_proteome_tag is not None and not self.is_custom(tag=existing_proteome_tag):
            raise ValueError(f"Protein with tag {tag} already exists in the proteome {existing_proteome_tag} which is not a custom proteome. Uniprot proteomes must not be modified.")
        
        query = (
            "MERGE (protein:Protein {tag : $tag}) "
            "ON CREATE SET "
            "    protein.created_at = timestamp(), "
            "    protein.viewed = 0 "
            "SET "
            "    protein.gene_name = $gene_name, "
            "    protein.gene_names = $gene_name, "
            "    protein.protein_name = $protein_name, "
            "    protein.reviewed = true, "
            "    protein.custom = true, "
            "    protein.proteome_tag = $proteome_tag, "
            "    protein.aa_length = CASE WHEN $sequence IS NULL THEN protein.aa_length ELSE size($sequence) END, "
            "    protein.modified_at = timestamp(), "
            "    protein.s = toLower($gene_name)+' '+toLower($tag)+' '+toLower($protein_name) "
            "WITH protein "
            "MATCH (proteome:Proteome {tag : $proteome_tag}) "
            "MERGE (protein)-[:IN_PROTEOME]->(proteome) "
            "SET proteome.modified_at = timestamp() "
            "WITH protein "
            "WHERE $sequence IS NOT NULL "
            "MERGE (s:Sequence {hash : apoc.util.md5([$sequence]), version : 1}) "
            "ON CREATE SET s.content = $sequence "
            "MERGE (protein)-[:HAS_SEQUENCE]->(s) "
        )
        try:
            self._driver.execute_query(query_=query, routing_="w", database_="neo4j",
                                        tag=tag,
                                        gene_name=gene_name,
                                        protein_name=protein_name,
                                        sequence=sequence,
                                        proteome_tag=proteome_tag,
                                        user_tag=user_tag)
            return True
        except Exception as e:
            print(e)
            return False
