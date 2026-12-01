from fastapi import APIRouter, Depends, Request, BackgroundTasks
from lib.database.Database import get_db
from lib.database.abstract.Database import DatabaseABC
from fastapi.exceptions import HTTPException
from typing import List, Dict
from config.exceptions.HTTPExceptions import user_role_too_low, user_not_found
from config.settings.email import get_email_settings
from config.enums.users.roles import UserRolesEnum
from config.models.user import UserModel,  UsersAdminResponse, UseRoleReponseModel, PublicUser, UserCreateModel, UserInsertModel
from config.models.parameter import APIParamString, APIParamInt
from services.encryption import verify_password
from services.users import is_user_admin, get_user_from_token, is_user_at_least_group_curator
from services.mail import send_email_in_background
from lib.mfa.mfa import mfa_runtime
from services.enums import get_enum_as_dict

from config.settings.general import get_general_settings
from config.models.news.news import NewsInsertModel
EMAIL_SETTINGS = get_email_settings()
GENERAL_SETTINGS = get_general_settings()

router = APIRouter(dependencies=[Depends(get_user_from_token)],
    prefix="/api/users",
    tags=["Token", "Authentication","UserModel"]
    )



@router.get("",summary="Returns the user tags in the database")
def get_user_tags(limit : int = None, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List[str]:
    return db.users.get_tags(limit=limit)


@router.post("", summary="Add a new user to the database.")
def add_user_to_the_database(background_task : BackgroundTasks, user_props : UserCreateModel, user : UserModel = Depends(is_user_at_least_group_curator), db : DatabaseABC = Depends(get_db)):
    """
    Adds a user to the database. Requires at least group curator rights.

    Group curators can only create users for research groups they are a
    member of and cannot assign a role above their own.
    """
    if user.role < UserRolesEnum.ADMIN:
        own_group_tags = set(db.research_groups.find(user_tags=[user.tag], limit=None))
        for research_group_tag in user_props.research_group_tags:
            if research_group_tag not in own_group_tags:
                raise HTTPException(status_code=403, detail="Group curators can only create users for their own research groups.")
        if user_props.role > user.role:
            raise user_role_too_low

    # every user must be a member of at least one research group - validate all groups before creating the user
    for research_group_tag in user_props.research_group_tags:
        if not db.research_groups.exists(research_group_tag):
            raise HTTPException(status_code=404, detail=f"Research group with tag {research_group_tag} not found.")
    tag = db.users.get_new_tag() 
    plain_pw = db.users.create_plain_password() 
    hashed_pw = db.users.hash_password(plain_pw)
    user_props = UserInsertModel(**user_props.model_dump(), tag=tag, password=hashed_pw)
    ok = db.users.insert(user_props)
    if not ok:
        raise HTTPException(status_code=500, detail="Could not insert user in the database.")

    # Link user to their research groups
    for research_group_tag in user_props.research_group_tags:
        db.research_groups.insert_users(tag=research_group_tag, user_tags=[tag])

    
    send_email_in_background(background_tasks=background_task,
                             subject="Account generated.",
                             email_to=[user_props.email],
                             include_setting_cc=False, #do not include the setting based ccs
                             body={
                                 "app_name" : GENERAL_SETTINGS.app_name,
                                 "first_name" : user_props.firstname,
                                 "password" : plain_pw,
                                 "url" : GENERAL_SETTINGS.url
                             },
                             template_name=EMAIL_SETTINGS.mail_account_generated_template)
    
    db.news.insert(NewsInsertModel(content=f"{user_props.firstname} {user_props.lastname} joined the MitoCube. Welcome!.", title="New user", user_tag=tag))



@router.get("/count", summary="Returns the number of users in the database.")
def count_user_db(exclude_inactive : bool = True, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> int:
    """Returns the number of users in the database.
    
    Parameters
    ----------
    exclude_inactive : bool, optional   
        If True, inactive users are not counted, by default True
        
    Returns     
    -------
    int
        The number of users in the database.
    """
    return db.users.count(exclude_inactive=exclude_inactive)

@router.get("/q")
def query_user_db(search_string : str = None, roles : str = None, limit : int = 40, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List[str]:
    """Query user in the database and returns the tags 

    Parameters
    ----------
    search_string : str, optional
        The search string to query users, by default None
    roles : str, optional
        The user roles (UserRolesEnum ints) to filter for as a semicolon
        separated string, e.g. roles=2;4, by default None
    limit : int, optional
        The maximum number of user tags to return, by default 40

    Returns
    -------
    List[str]
        A list of user tags matching the search criteria.
    """

    try:
        roles = APIParamInt(param=roles).param
    except ValueError:
        raise HTTPException(422, "Invalid user role provided.")
    if roles is not None:
        try:
            roles = [int(UserRolesEnum(role)) for role in roles]
        except ValueError:
            raise HTTPException(422, "Invalid user role provided.")
    return db.users.find(search_string, roles=roles, limit=limit)

@router.get("/q/scope")
def query_user_db_in_submission_scope(search_string : str = None, roles : str = None, limit : int = 40, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> List[str]:
    """Query users restricted to those that created or collaborate on submissions within the
    requesting user's submission scope (own research group, own/collaborated submissions,
    consortium-shared and published submissions). Curators/admins get the unscoped result.

    Parameters are identical to /q.
    """
    try:
        roles = APIParamInt(param=roles).param
    except ValueError:
        raise HTTPException(422, "Invalid user role provided.")
    if roles is not None:
        try:
            roles = [int(UserRolesEnum(role)) for role in roles]
        except ValueError:
            raise HTTPException(422, "Invalid user role provided.")
    scope_tags = db.submission_filter.get_user_submission_scope_tags(user_tag = user.tag)
    if scope_tags is None:
        return db.users.find(search_string, roles=roles, limit=limit)
    return db.users.find_by_submission_scope(scope_tags, search_string=search_string, roles=roles, limit=limit)
    
@router.post("/pw", summary="Allows users to change the password for themselves.")
def change_password(updated_pw: Dict[str, str], user: UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)):
    """Change the authenticated user's password."""
    old_password = updated_pw.get("old_password")
    new_password = updated_pw.get("password")

    if not old_password or not new_password:
        raise HTTPException(422, "Old and new password are required.")
    if old_password == new_password:
        raise HTTPException(422, "New password must be different from the current password.")

    db_user = db.users.get_user_by_tag(user.tag)
    if db_user is None or db_user.password is None:
        raise HTTPException(404, "User not found.")

    if not verify_password(old_password, db_user.password.get_secret_value()):
        raise HTTPException(401, "Current password is incorrect.")

    try:
        hashed = db.users.hash_password(new_password)
    except ValueError as e:
        raise HTTPException(422, str(e))

    if not db.users.update(tag=user.tag, user_props={"password": hashed}):
        raise HTTPException(400, "Could not update password.")
    

@router.post("/{user_tag}/reset", summary="Resets a user account: generates a new password, disables MFA and emails the new password. Requires admin rights.")
def reset_user_account(background_task : BackgroundTasks, user_tag : str, user : UserModel = Depends(is_user_admin), db : DatabaseABC = Depends(get_db)):
    """Resets a user account. Limited to admin users.

    Generates a new random password, disables the user's MFA and sends the
    new password to the user's email address. The user then logs in with the
    new password and goes through the same first-login procedure as a new
    account, including the MFA setup.
    """
    db_user = db.users.get_user_by_tag(user_tag)
    if db_user is None:
        raise user_not_found

    plain_pw = db.users.create_plain_password()
    hashed_pw = db.users.hash_password(plain_pw)
    if not db.users.update(tag=user_tag, user_props={"password": hashed_pw, "mfa_enabled": False, "mfa_secret": None}):
        raise HTTPException(status_code=500, detail="Could not reset user account.")

    mfa_runtime.reset_attempts(user_tag)
    mfa_runtime.clear_challenge(user_tag)
    mfa_runtime.reset_login_failures(f"email:{db_user.email}")

    send_email_in_background(background_tasks=background_task,
                             subject="Account reset.",
                             email_to=[db_user.email],
                             include_setting_cc=False,
                             body={
                                 "app_name" : GENERAL_SETTINGS.app_name,
                                 "first_name" : db_user.firstname,
                                 "password" : plain_pw,
                                 "url" : GENERAL_SETTINGS.url
                             },
                             template_name=EMAIL_SETTINGS.mail_account_reset_template)
    return {"success": True}


@router.post("/{user_tag}/reset_mfa", summary="Resets the multi-factor authentication of a user. Requires admin rights.")
def reset_user_mfa(background_task : BackgroundTasks, user_tag : str, user : UserModel = Depends(is_user_admin), db : DatabaseABC = Depends(get_db)):
    """Disables the MFA of a user so they can set it up again on the next login.

    Limited to admin users, e.g. if the user lost access to their
    authentication device. The password is unchanged; the user logs in with
    their existing password and is guided through the MFA setup again.
    """
    db_user = db.users.get_user_by_tag(user_tag)
    if db_user is None:
        raise user_not_found
    if not db_user.mfa_enabled:
        raise HTTPException(status_code=422, detail="MFA is not enabled for this user.")

    if not db.users.update(tag=user_tag, user_props={"mfa_enabled": False, "mfa_secret": None}):
        raise HTTPException(status_code=500, detail="Could not reset MFA.")

    mfa_runtime.reset_attempts(user_tag)
    mfa_runtime.clear_challenge(user_tag)

    send_email_in_background(background_tasks=background_task,
                             subject="Multi-factor authentication reset.",
                             email_to=[db_user.email],
                             include_setting_cc=False,
                             body={
                                 "app_name" : GENERAL_SETTINGS.app_name,
                                 "first_name" : db_user.firstname,
                                 "url" : GENERAL_SETTINGS.url
                             },
                             template_name=EMAIL_SETTINGS.mail_mfa_reset_template)
    return {"success": True}


@router.get("/full",  response_model=UsersAdminResponse)
def get_users(user : UserModel = Depends(is_user_admin), db : DatabaseABC = Depends(get_db)):
    """
    Returns a list of users, requires admin rights.
    Full indicates that the full information of a user is provided.
    """
    users = db.users.get_users()
    return {"users" : users}



@router.get("/public", response_model=List[PublicUser])
def get_collaborators(tags : str = None, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)):
    """
    Returns collaborators, which is essential Users with a different response model (e.g. non sensitive information.)
    The response model defines the information that the API returns
    """
    return db.users.get_users_by_tags(tags=APIParamString(param=tags).param)
    


@router.get("/roles", summary="Returns the available user roles and names", response_model=UseRoleReponseModel)
def get_user_roles(user : UserModel = Depends(get_user_from_token)):
    """Returns the user role enumerator."""
    return UseRoleReponseModel()


@router.get("/{user_tag}", summary="Returns the public user information of a user by its label.", response_model=PublicUser)
def get_user(user_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)):
    """Deletes specific user. Returns an error if token does not belong to admin"""
    user_from_db = db.users.get_user_by_tag(user_tag)
    if user_from_db is None : raise user_not_found
    return user_from_db


@router.delete("/{user_tag}", summary="Deletes a user. Requires admin rights.")
def delete_user(user_tag : str, user : UserModel = Depends(is_user_admin)):
    """Deletes specific user. Returns an error if token does not belong to admin"""    
    

@router.get("/roles/{user_tag}", summary="Returns the roles of a user by its tag.", response_model=int)
def get_user_role(user_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> int:
    """Returns the role of a user by its tag."""
    user_from_db = db.users.get_user_by_tag(user_tag)
    if user_from_db is None:
        raise user_not_found
    return user_from_db.role 


@router.get("/{user_tag}/submissions/count", summary="Returns the number of submissions of a user by its tag.")
def count_user_submissions(user_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> int:
    """Counts the number of submissions for a user by its tag."""
    if not db.users.exists(tag = user_tag): raise user_not_found
    return len(db.submission_filter.filter_by_user(user_tags=[user_tag]))

## inconsistent!  - change to have user_label in url 

@router.post("/{user_tag}/block", summary="Block a user and grant the PI of the user's research group the same access rights. Requires admin rights.")
def block_user(user_tag : str, user : UserModel = Depends(is_user_admin), db : DatabaseABC = Depends(get_db)):
    """Blocks the user. Limited to admin users.

    The user is not deleted. To make sure the user's work stays accessible,
    the heads (PI) of the user's research groups are added as collaborators
    to all submissions the user owns or collaborates on, giving them the same
    access rights as the blocked user.
    """
    db_user = db.users.get_user_by_tag(user_tag)
    if db_user is None:
        raise user_not_found

    pi_tags = []
    for group_tag in db_user.research_group_tags:
        for head_tag in db.research_groups.get_heads(tag = group_tag):
            if head_tag != user_tag and head_tag not in pi_tags:
                pi_tags.append(head_tag)

    transferred_submissions = []
    if len(pi_tags) > 0:
        for role in ["creator", "collaborator"]:
            for submission_tag in db.submissions.filter_by_user(user_tags = [user_tag], role = role, limit = None, ordered = False):
                db.submissions.set_collaborators(tag = submission_tag, collaborator_tags = pi_tags, replace = False)
                if submission_tag not in transferred_submissions:
                    transferred_submissions.append(submission_tag)

    db.users.block_user_by_tag(tag = user_tag)
    return {"success" : True, "pi_tags" : pi_tags, "transferred_submission_tags" : transferred_submissions}


@router.post("/{user_tag}/unblock", summary="Unblock a user. Requires admin rights.")
def unblock_user(user_tag : str, user : UserModel = Depends(is_user_admin), db : DatabaseABC = Depends(get_db)):
    """Unblocks a previously blocked user so they can login again.
    Limited to admin users."""
    if not db.users.exists(tag = user_tag):
        raise user_not_found
    if not db.users.unblock_user_by_tag(tag = user_tag):
        raise HTTPException(status_code=500, detail="Could not unblock user.")
    return {"success" : True}


@router.post("/{user_tag}/request_email_verification", summary="Requires the user to verify their email address at the next login. Requires admin rights.")
def request_email_verification(user_tag : str, user : UserModel = Depends(is_user_admin), db : DatabaseABC = Depends(get_db)):
    """Resets the user's email verification timestamp so that the next login
    requires a fresh verification code sent to the user's email address.
    Limited to admin users, e.g. to periodically confirm that users still
    have access to their registered email address."""
    if not db.users.exists(tag = user_tag):
        raise user_not_found
    if not db.users.set_email_verified_at(tag = user_tag, verified_at = None):
        raise HTTPException(status_code=500, detail="Could not request email verification.")
    return {"success" : True}


@router.post("/{user_tag}/role", summary="Change the role of a user. Requires admin rights.")
def change_user_role(user_tag : str, role : int, user : UserModel = Depends(is_user_admin), db : DatabaseABC = Depends(get_db)) -> bool:
    """Changes the role of a user. Limited to admin users."""
    if not db.users.exists(tag = user_tag):
        raise user_not_found
    try:
        role = int(UserRolesEnum(role))
    except ValueError:
        raise HTTPException(422, "Invalid user role provided.")
    if role > int(user.role):
        raise user_role_too_low
    return db.users.update(tag = user_tag, user_props = {"role": role})

@router.get("/{user_tag}/exists", summary="Checks if a user exists by its tag.")
def check_if_user_exists(user_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> bool:
    """Checks if a user exists by its tag."""
    return db.users.exists(tag = user_tag)

@router.get("/{user_tag}/is_active", summary="Checks if a user is active by its tag.")
def check_if_user_is_active(user_tag : str, user : UserModel = Depends(get_user_from_token), db : DatabaseABC = Depends(get_db)) -> bool:
    """Checks if a user is active by its tag."""
    return db.users.is_user_active(tag = user_tag)

    
    
