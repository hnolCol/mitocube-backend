import os 
import time
import requests 
from typing import List, Dict, Optional
#internal imports 
from config.models.annotations.proteome import ProteomeModel
from config.models.annotations.uniprot import API_UniprotAnnotationsModel

from ..ftp import list_ftp_directory, downloadFileFromFTP
from services.paths.utils import getPathToResources, check_dir_exists
from services.read_text import tsv_string_to_dataframe
from services.regex import get_cursor_from_header_link
from pydantic import BaseModel
import pandas as pd 
import gzip
from io import StringIO
#https://rest.uniprot.org/uniprotkb/search?compressed=true&fields=accession%2Creviewed%2Cid%2Cprotein_name%2Cgene_names%2Corganism_name%2Clength%2Cgo_p%2Cgo_c%2Cgo_f&format=tsv&query=%28%28proteome%3AUP000005640%29%29&size=500

def _get_with_retries(url : str, params : Dict = None, max_retries : int = 3, timeout : int = 60) -> requests.Response:
    """Performs a GET request with retries and exponential backoff. 
    Retries on connection errors, Uniprot server errors (5xx) and rate limits
    (429 Too Many Requests, waiting for the Retry-After header when given).
    Other client errors (4xx) are raised immediately as they are not transient.
    
    Parameters
    ----------
    url : str
        The url to request.
    params : Dict, optional
        The query parameters, by default None
    max_retries : int, optional
        The maximum number of attempts, by default 3
    timeout : int, optional
        The request timeout in seconds, by default 60

    Returns
    -------
    requests.Response
        The response of the last (successful) request.
    """
    last_error = None
    for attempt in range(max_retries):
        try:
            rr = requests.get(url, params=params, timeout=timeout)
            if rr.status_code == 429:
                retry_after = rr.headers.get("Retry-After")
                if retry_after is None:
                    raise requests.exceptions.HTTPError(f"429: Too Many Requests for url: {url}", response=rr)
                time.sleep(min(float(retry_after), 60))
            else:
                if rr.status_code >= 500:
                    rr.raise_for_status()
                return rr
        except requests.exceptions.HTTPError as e:
            if e.response is not None and 400 <= e.response.status_code < 500 and e.response.status_code != 429:
                raise e
            last_error = e
        except requests.exceptions.RequestException as e:
            last_error = e
        time.sleep(2 ** attempt)
    raise Exception(f"There was an error retrieving data from Uniprot after {max_retries} attempts. " + str(last_error))


def get_canonical_protein_accessions(proteome_tag : str, proteins_api_url : str = "https://www.ebi.ac.uk/proteins/api/proteomes/genecentric/") -> List[str]:
    """Returns the canonical UniProtKB accessions of the proteome - one entry
    per gene, as offered by the Uniprot website downloads. Uses the gene-centric
    endpoint of the EBI Proteins API which lists the canonical entry for every
    gene of the proteome. Without this, a proteome query returns all UniprotKB
    entries of the organism including isoforms (e.g. 229,000 instead of 21,900
    entries for the mouse reference proteome).

    Parameters
    ----------
    proteome_tag : str
        The Uniprot proteome tag (e.g. UP000000589).
    proteins_api_url : str, optional
        The gene-centric endpoint of the Proteins API, by default the EBI URL.

    Returns
    -------
    List[str]
        The canonical UniprotKB accessions (one per gene).
    """
    rr = _get_with_retries(f"{proteins_api_url}{proteome_tag}")
    rr.raise_for_status()
    data = rr.json()
    return [gene["gene"]["accession"] for gene in data.get("canonicalGene", []) if gene.get("gene", {}).get("accession")]

def download_proteome_annotations(annotationUrl : str,
                                  proteome_tags : List[str],
                                  apiParamModel : BaseModel = API_UniprotAnnotationsModel,
                                  add_proteome_callback = None,
                                  reviewed : bool = False,
                                  one_per_gene : bool = False,
                                  user_tag : str = None,
                                  chunc_callback = None) -> int:
    """
    Download annotations from Uniprot Server using proteome upid. 
    The function utilizes pagination (e.g. downloads sets of 500 entries per API get request)
    and merges all pages into a single pandas dataframe before the protein entries
    are written to the database (all-or-nothing). If a single page fails to download 
    or to parse, the complete update is aborted before any protein is inserted. 
    The proteome node itself (incl. the updating flag) is created up front so that 
    the ongoing update is visible to the frontend. 
    This prevents half-finished (partial) proteome updates when the Uniprot API 
    fails midway. Transient server errors are retried with exponential backoff. 
    Settings for the API call and fields are defined in the apiParamModel BaseModel 
    """
    N = 0
    ##get proteome information 
    #check proteome exists 
    for proteome_tag in proteome_tags:
        proteome_info = _get_with_retries(f"https://www.ebi.ac.uk/proteins/api/proteomes?offset=0&size=1&upid={proteome_tag}")
        uniprot_proteome_info = proteome_info.json()
        if len(uniprot_proteome_info) == 0:
            raise ValueError("The proteome was not found in the Uniprot database. ")
        uniprot_proteome_info[0]["reviewed"] = bool(reviewed)
        uniprot_proteome_info[0]["one_per_gene"] = bool(one_per_gene)
        if add_proteome_callback is not None:
            add_proteome_callback(proteome_tag, uniprot_proteome_info[0])
        #download all pages first - nothing is inserted into the database until
        #the complete proteome has been retrieved and parsed successfully. 
        pages = []
        if one_per_gene:
            #one sequence per gene: download only the canonical entries listed by
            #the gene-centric endpoint of the Proteins API instead of all
            #UniprotKB entries of the proteome (which include isoforms).
            accessions = get_canonical_protein_accessions(proteome_tag)
            if len(accessions) == 0:
                raise ValueError("The gene-centric (one sequence per gene) representation of the proteome was not found in the Uniprot database. ")
            accession_chunk_size = 100
            for accession_start in range(0, len(accessions), accession_chunk_size):
                accessions_chunk = accessions[accession_start : accession_start + accession_chunk_size]
                uniprot_query = "(" + " OR ".join(f"accession:{accession}" for accession in accessions_chunk) + ")"
                apiParams = apiParamModel(query=uniprot_query)
                #the accession chunks are requested back to back - a short pause
                #avoids running into the Uniprot API rate limit (429).
                time.sleep(1)
                rr = _get_with_retries(annotationUrl, params=apiParams.model_dump())
                rr.raise_for_status()
                pages.append(tsv_string_to_dataframe(gzip.decompress(rr.content)))
                print(f"{sum(page.index.size for page in pages)} proteins downloaded.")
        else:
            uniprot_query = f"((proteome:{proteome_tag}) AND (reviewed:{'true' if reviewed else 'false'}))" if reviewed else f"(proteome:{proteome_tag})"
            apiParams = apiParamModel(query=uniprot_query)
            rr = _get_with_retries(annotationUrl, params=apiParams.model_dump())
            rr.raise_for_status()
            # Extract the zip file
            pages.append(tsv_string_to_dataframe(gzip.decompress(rr.content)))
            while "Link" in rr.headers: #if there is no link in the response, last page is reached.
                print("Found link, going to next page.")
                headers = rr.headers
                #get pointer from headers
                try:
                    pointerFromHeaderLink = get_cursor_from_header_link(headers["link"])
                except Exception as e:
                    raise Exception(f"There was an error extracting the cursor from header link.  {headers['link']}. "+str(e))
                    
                updatedApiParams = apiParams.model_copy(update={"cursor" : pointerFromHeaderLink})
                #get cursor for next link
                rr = _get_with_retries(annotationUrl, params=updatedApiParams.model_dump())
                rr.raise_for_status()
                pages.append(tsv_string_to_dataframe(gzip.decompress(rr.content)))
                print(f"{sum(page.index.size for page in pages)} proteins downloaded.")
        proteome_entries = pages[0] if len(pages) == 1 else pd.concat(pages, ignore_index=True)
        #the complete proteome was downloaded - only now the protein entries
        #are written to the database (all-or-nothing). The proteome node itself
        #was created above (with the updating flag set) so that the update is
        #visible in the frontend while it is in progress.
        if chunc_callback is not None:
            chunc_callback(proteome_entries,proteome_tag,user_tag)
        N += proteome_entries.index.size
    return N


def downloadRecentProteomeFasta(proteome : ProteomeModel,
                                domain : str = "ftp.uniprot.org",
                                path : str = "/pub/databases/uniprot/current_release/knowledgebase/reference_proteomes"):
    """
    Download a reference proteome data file using Uniprot's puid
    """
    #merge domain and upid to path
    pathToReferenceProteome = "/".join([path,proteome.domain,proteome.upid])
    #extract basename and path in list of dicts
    filesInDir : Dict[str : str] = dict([(os.path.basename(filePath), filePath) for filePath in list_ftp_directory(domain,pathToReferenceProteome)])
    if not len(filesInDir):
        raise ValueError("No files detected on ftp server. Please check proteome entries. Provided: " + str(proteome))

    rr = requests.get("https://www.ebi.ac.uk/proteins/api/proteomes", {"upid" : proteome.upid})
    rr.raise_for_status()
    data = rr.json()[0] #should only be a single result, index == 0 
    taxonomy = data["taxonomy"] ## the taxonomy id (4 digists) is also present in the files of the reference proteomes  
    protomeName = data["name"]
    #prepare download folder

    if check_dir_exists(os.path.join(getPathToResources(),"Proteomes",proteome.upid),True,True):

        print(os.listdir("./resources/proteomes"))
    
        print(f"Download fasta file for {protomeName} - {proteome.upid}")
        fastaFileName = f"{proteome.upid}_{taxonomy}.fasta.gz"
        if fastaFileName in filesInDir:
            downloadFileFromFTP(filePath=filesInDir[fastaFileName],domain=domain, downloadPath="./resources/proteomes/download.fasta.gz")
        raise ValueError(f"FastaFileName {fastaFileName} was not found in the ftp dir.")
