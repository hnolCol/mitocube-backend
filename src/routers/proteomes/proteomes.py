from fastapi import APIRouter, Depends, BackgroundTasks, HTTPException
from lib.database.Database import get_db, Database
from lib.database.abstract.Database import DatabaseABC
from typing import Dict, List, Literal
from fastapi.concurrency import run_in_threadpool
from services.users import is_user_admin, is_user_at_least_curator, get_user_from_token
from services.mail import async_send_email



from config.models.user import UserModel
from config.enums.users.roles import UserRolesEnum
from config.models.parameter import APIParamString
from config.models.calculations.quantile import QuantileModel
from config.models.custom_protein import CustomProteinInsertModel

from config.settings.general import get_general_settings
from config.settings.email import get_email_settings
from config.settings.proteomes.control_proteomes import get_control_proteome_settings
from config.models.permissions import PermissionResponseModel

GENERAL_SETTINGS = get_general_settings()
EMAIL_SETTINGS = get_email_settings()
router = APIRouter(dependencies=[Depends(get_user_from_token)],
    prefix="/api/proteomes",
    tags=["Proteomes"]
    )



@router.get("/q", response_model=List[str])
def get_proteomes(search_string : str, limit : int = None, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List[str]:
    "Returns the proteome tags that match the search string."
    return db.proteomes.find(search_string=search_string, limit=limit)


@router.get("/count", response_model=int)
def get_proteome_count(user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> int:
    "Returns the number of proteomes in the database."
    return db.proteomes.count()

@router.get("/permissions", response_model=PermissionResponseModel)
def get_proteome_permissions(user : UserModel = Depends(get_user_from_token)) -> PermissionResponseModel:
    "Returns the permissions for all proteomes. Either the user can create/write all proteomes or none."
    
    return PermissionResponseModel(
        user_tag = user.tag, 
        role = user.role,
        create=user.role >= UserRolesEnum.GROUP_CURATOR,
        update=user.role >= UserRolesEnum.GROUP_CURATOR,
        upload=user.role >= UserRolesEnum.CURATOR
    )

@router.get("/custom", response_model=List[str])
def get_custom_proteomes(user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List[str]:
    "Returns all proteome tags that are custom proteomes (e.g. the control proteome). Custom proteomes can be extended by manually inserted protein entries."
    return [tag for tag in db.proteomes.find(search_string="") if db.proteomes.is_custom(tag=tag)]

@router.get("/protein_exists/{protein_tag}")
def get_protein_exists(protein_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> Dict:
    """Returns if a protein with the given tag already exists in the database 
    and to which proteome it belongs. Used e.g. to warn users before a custom 
    protein entry updates an existing protein."""
    proteome_tag = db.proteomes.get_proteome_by_protein_tag(protein_tag=protein_tag)
    return {"exists" : proteome_tag is not None, "proteome_tag" : proteome_tag}

@router.post("/{proteome_tag}/custom_protein", response_model=Dict)
def add_custom_protein_to_proteome(proteome_tag : str, protein : CustomProteinInsertModel, user : UserModel = Depends(is_user_at_least_curator), db : DatabaseABC = Depends(get_db)) -> Dict:
    """Adds a manually defined protein entry (e.g. an artificial antibody) to a custom proteome (e.g. the control proteome).
    Requires at least curator rights. Non-custom (e.g. Uniprot) proteomes cannot be modified.
    
    Parameters
    ----------
    proteome_tag : str
        The tag of the custom proteome.
    protein : CustomProteinInsertModel
        The protein information (tag, gene_name, protein_name and optionally the sequence).
    user : UserModel, optional
        The user that adds the protein, by default Depends(is_user_at_least_curator)
    """
    if not db.proteomes.exists(tag=proteome_tag):
        raise HTTPException(status_code=404, detail="Proteome not found.")
    if not db.proteomes.is_custom(tag=proteome_tag):
        raise HTTPException(status_code=403, detail=f"The proteome {proteome_tag} is not a custom proteome. Only custom proteomes (e.g. the control proteome) can be extended with manual protein entries.")
    try:
        success = db.proteomes.insert_custom_protein(proteome_tag=proteome_tag, tag=protein.tag, gene_name=protein.gene_name, protein_name=protein.protein_name, sequence=protein.sequence, user_tag=user.tag)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not success:
        raise HTTPException(status_code=500, detail="There was an error when inserting the protein into the database.")
    return {"message" : f"The protein {protein.tag} was added to the proteome {proteome_tag}.", "proteome_tag" : proteome_tag, "protein_tag" : protein.tag}

@router.get("/{proteome_tag}/is_custom", response_model=bool)
def get_proteome_is_custom(proteome_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> bool:
    "Returns if the proteome is a custom proteome (e.g. the control proteome). Custom proteomes can be extended by manually inserted protein entries."
    if not db.proteomes.exists(tag=proteome_tag):
        raise HTTPException(status_code=404, detail="Proteome not found.")
    return db.proteomes.is_custom(tag=proteome_tag)

@router.get("/{proteome_tag}/is_reviewed", response_model=bool)
def get_proteome_is_reviewed(proteome_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> bool:
    "Returns if the proteome was imported with reviewed entries only. Used as the default for the reviewed setting when updating the proteome."
    if not db.proteomes.exists(tag=proteome_tag):
        raise HTTPException(status_code=404, detail="Proteome not found.")
    return db.proteomes.is_reviewed(tag=proteome_tag)

@router.get("/{proteome_tag}/is_one_per_gene", response_model=bool)
def get_proteome_is_one_per_gene(proteome_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> bool:
    "Returns if the proteome was imported with one sequence per gene (the gene-centric canonical entries). Used as the default for the one-per-gene setting when updating the proteome."
    if not db.proteomes.exists(tag=proteome_tag):
        raise HTTPException(status_code=404, detail="Proteome not found.")
    return db.proteomes.is_one_per_gene(tag=proteome_tag)

@router.get("/{proteome_tag}")
def get_proteome_by_tag(proteome_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> Dict:
    "Returns the proteome information for the given proteome tag."
    if not db.proteomes.exists(tag=proteome_tag):
        raise HTTPException(status_code=404, detail="Proteome not found.")
    return db.proteomes.get(tag=proteome_tag)

@router.get("/{proteome_tag}/text", response_model=str)
def get_proteome_text(proteome_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> str:
    "Returns the proteome information for the given proteome tag."
    if not db.proteomes.exists(tag=proteome_tag):
        raise HTTPException(status_code=404, detail="Proteome not found.")
    return db.proteomes.get_text(tag=proteome_tag)

@router.get("/{proteome_tag}/update_progress", response_model=Dict)
def get_proteome_update_progress(proteome_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> Dict:
    """Returns the updating state of the proteome and the progress of a running insert.
    The progress (n_inserted of n_total entries) refers to the insertion of the
    proteome entries into the database which dominates the runtime compared to
    the download from Uniprot. The counters are null while the proteome is not
    being updated or while the download is still in progress."""
    if not db.proteomes.exists(tag=proteome_tag):
        raise HTTPException(status_code=404, detail="Proteome not found.")
    return db.proteomes.get_update_progress(tag=proteome_tag)

@router.get("/{proteome_tag}/is_updating", response_model=bool)
def get_proteome_state(proteome_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> bool:
    "Returns the proteome state (e.g. is updating or ready) for the given proteome tag."
    if not db.proteomes.exists(tag=proteome_tag):
        raise HTTPException(status_code=404, detail="Proteome not found.")
    is_updating = db.proteomes.is_updating(tag=proteome_tag)
    return is_updating if is_updating is not None else False


@router.get("/{proteome_tag}/created_at")
def get_proteome_created_at(proteome_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> float|int:
    "Returns the proteome created_at (e.g. is updating or ready) for the given proteome tag."
    if not db.proteomes.exists(tag=proteome_tag):
        raise HTTPException(status_code=404, detail="Proteome not found.")
    return db.proteomes.get_created_at(tag=proteome_tag)


@router.get("/{proteome_tag}/proteins/count", response_model=int)
def get_proteome_protein_count(proteome_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> int:
    "Returns the number of proteins for the given proteome tag."
    if not db.proteomes.exists(tag=proteome_tag):
        raise HTTPException(status_code=404, detail="Proteome not found.")
    return db.proteomes.get_protein_count(tag=proteome_tag)


@router.post("")
def add_protein_by_proteome_tag(background_task : BackgroundTasks, proteome_tag: str, reviewed : bool = None, one_per_gene : bool = None, user : UserModel = Depends(is_user_admin), db : DatabaseABC = Depends(get_db)):
    """Adds proteins from Uniprot
    including the annotations and sequence information. If the proteome already exists,
    the entries are updated (upsert). If the reviewed parameter is not given, the 
    reviewed state of an existing proteome is preserved (defaults to True for new proteomes).

    Parameters
    ----------
    proteome_id : str
        The Uniprot proteome tag.
    user : UserModel, optional
        The user that added the proteome to the database, by default Depends(is_user_admin)
    """
    proteome_tags = APIParamString(param=proteome_tag).param
    if proteome_tags is None:
        raise HTTPException(status_code=400, detail="No proteome tag given.")
    if reviewed is None:
        #preserve the reviewed state of existing proteomes when not explicitly specified
        reviewed = db.proteomes.is_reviewed(tag=proteome_tags[0]) if db.proteomes.exists(tag=proteome_tags[0]) else True
    if one_per_gene is None:
        #preserve the one-sequence-per-gene state of existing proteomes when not explicitly specified
        one_per_gene = db.proteomes.is_one_per_gene(tag=proteome_tags[0]) if db.proteomes.exists(tag=proteome_tags[0]) else False
    for tag in proteome_tags:
        if db.proteomes.exists(tag=tag) and db.proteomes.is_updating(tag=tag):
            raise HTTPException(status_code=409, detail=f"The proteome with tag {tag} is currently updating. Please try again later.")
    background_task.add_task(_insert_uniprot_proteome_task, proteome_tags=proteome_tags, reviewed=reviewed, one_per_gene=one_per_gene, user=user)
    return {"message" : f"The proteome(s) {proteome_tag} are being updated in the background. You will be notified via mail when the update has finished."}

async def _insert_uniprot_proteome_task(proteome_tags : List[str], reviewed : bool, one_per_gene : bool, user : UserModel):
    """Downloads the given proteomes from Uniprot and inserts the entries into the
    database (upsert). Runs as a background task so that long downloads are not
    killed by the server (e.g. gunicorn) request timeout which would leave the
    proteome flagged as updating. The updating flag is reset by the database layer
    even if the download fails. The user is notified via mail when finished.
    """
    db : DatabaseABC = Database.DB()
    try:
        N = await run_in_threadpool(db.proteomes.insert_uniprot_proteome, proteome_tags=proteome_tags, reviewed=reviewed, one_per_gene=one_per_gene, user_tag=user.tag)
    except Exception as e:
        print(f"There was an error when retrieving data from Uniprot for proteomes {proteome_tags}: {e}")
        return
    await async_send_email(subject=f"Proteome {', '.join(proteome_tags)} added.",
                           email_to=[user.email],
                           include_setting_cc=True,
                           body={
                               "app_name" : GENERAL_SETTINGS.app_name,
                               "first_name" : user.firstname,
                               "proteome_tag" : ", ".join(proteome_tags),
                               "n_proteins" : N
                           },
                           template_name=EMAIL_SETTINGS.mail_proteome_added_template)
    
@router.get("/{proteome_tag}/correlation/{feature_tag}")
def get_feature_correlation_across_proteome(proteome_tag : str, feature_tag : str , filter_tag : str = None, direction : Literal["positive","negative","both"] = "positive", min_data_points : int = 5, limit : int = 20, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List:
    "" 
    if not db.features.exists(tag=feature_tag):
        raise HTTPException(status_code=404,detail=f"The feature was not found {feature_tag}")
    
    submission_tags = db.submission_filter.filter_by_attribute_value_tags(attribute_value_tags = [proteome_tag])
    submission_tags = [tag for tag in submission_tags if db.submission_has_dataset(tag = tag)]
    
    
    if len(submission_tags) == 0: raise HTTPException(status_code=404,detail=f"No submission tag with datatables found of the proteome_tag {proteome_tag}.")
    correlated_features = db.submissions.get_correlated_features(tags = submission_tags,
                                           feature_tag = feature_tag,
                                           filter_tag = filter_tag,
                                           direction = direction,
                                           limit = limit,
                                           min_data_points = min_data_points)
    return correlated_features.to_dict(orient="records")
    
    
@router.get("/{proteome_tag}/abundance")
def get_proteome_abundance(proteome_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> QuantileModel:
    if not db.proteomes.exist(tags = proteome_tag): raise HTTPException(status_code=404, detail="Proteome not found.")
    
    qs = db.proteomes.get_feature_abundance_dist(tag = proteome_tag)
    return qs 
    
    
    
    
    