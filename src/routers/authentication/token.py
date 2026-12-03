
from lib.database.Database import get_db
from lib.database.abstract.Database import DatabaseABC

from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response
import pyotp
import secrets

from config.models.user import UserModel
from config.models.token.token import TokenVerificationCode, TokenResponse, TokenValidResponse
from config.settings.general import get_general_settings
from config.settings.email import get_email_settings

from services.date import get_time_stamp
from services.mail import send_email_in_background
from services.random_generators import get_random_string
from services.users import get_user_from_login, get_user_from_token, check_pending_mfa_token, is_email_reverification_due
from services.encryption import create_access_token, check_for_verification_code_in_token
from services.auth_tokens import (
    REFRESH_COOKIE_NAME,
    clear_auth_cookies,
    create_session_tokens,
    revoke_refresh_token,
    rotate_refresh_token,
    set_auth_cookies,
)
from config.exceptions.HTTPExceptions import verification_code_incorrect, user_blocked, mfa_locked_out, token_not_valid_exception
from lib.mfa.mfa import mfa_runtime
from config.settings.token import get_mfa_settings
from config.settings.token import get_user_token_settings
from cryptography.fernet import Fernet


EMAIL_SETTINGS = get_email_settings()
GENERAL_SETTINGS = get_general_settings()
MFA_SETTINGS = get_mfa_settings()
token_settings = get_user_token_settings()

router = APIRouter(
    prefix="/api/auth/token",
    tags=["Token", "Authentication"]
    )

#print(MFA_SETTINGS.MFA_ENCRYPTION_KEY.get_secret_value(), "IN ROUTE")

fernet = Fernet(MFA_SETTINGS.MFA_ENCRYPTION_KEY.get_secret_value())

@router.post("/", response_description="Returns a jwt token This token still has to be verified by a one time password.", response_model=TokenResponse)
def login_for_access_token(background_task : BackgroundTasks, 
                           request : Request,
                           user : UserModel = Depends(get_user_from_login), 
                           verification_code : str = Depends(lambda : get_random_string(12))) -> TokenResponse:
    """
    Returns a jwt token upon successful. This token is not verified yet.

    Parameters
    ----------
    background_task : BackgroundTasks
        FastAPI background task to send email. 
    user : UserModel
        The user that is extracted from the token, by default Depends(get_user_from_login)
    verification_code : str
        The verification code , by default Depends(lambda : get_random_string(12))

    Returns
    -------
    TokenResponse
        The response of the HTTP Request. 
    """
    if mfa_runtime.is_locked_out(user.tag):
        raise mfa_locked_out

    # Periodically prove that the user still has access to their registered
    # email address: MFA-enabled users skip the emailed code by default, so
    # after the configured interval they are sent a fresh code at login.
    reverify_email_due = is_email_reverification_due(user, GENERAL_SETTINGS.email_reverification_interval_days)


    if not user.mfa_enabled or reverify_email_due:
        #send code to setup the mfa for the user. This is a one time code that is valid for 15 min.
        mfa_runtime.store_challenge(user.tag, verification_code, ttl=token_settings.expires_after_minutes)
        send_email_in_background(
            background_tasks=background_task,
            subject="Token Verification",
            email_to=[user.email],
            cc = [],
            include_setting_cc=False,
            body={
                "app_name" : GENERAL_SETTINGS.app_name,
                "first_name" : user.firstname,
                "verification_code" : verification_code
            },
            template_name=EMAIL_SETTINGS.mail_verification_template
        )
        #create jwt token with just the id and the verification code
    jwt_token = create_access_token(
                        user.model_dump(),
                        key_subset=["tag"],
                        add_dict={
                            "purpose" : "mfa_pending",
                            "reverify_email" : reverify_email_due,
                            # "verification_code" : verification_code,
                            },
                        expires_delta=token_settings.expires_after_minutes)
    
    return TokenResponse(success=True,token=jwt_token,verified=False, mfa_enabled=user.mfa_enabled, reverify_email=reverify_email_due)



@router.get("/valid", 
            response_description="Checks if a token from local storage is valid and returns the user's role and details",
            response_model=TokenValidResponse)
def check_token(user : UserModel = Depends(get_user_from_token)):
    """
    Checks if a token from local storage is valid and returns the user's role and tag. 
    
    Parameters
    ----------
    user : UserModel
    
    Returns
    -------
    TokenValidResponse 
        If the token is valid a response is made, otherwise a HTTP Exception is raised in the Depends(get_user_from_token)
    """
    return TokenValidResponse(
        success=True,
        role = user.role, 
        verified = True, 
        tag=user.tag)


@router.post("/refresh",
             response_description="Rotates the refresh-token cookie and issues a fresh access-token cookie. Refresh tokens are valid for at most 3 days.",
             response_model=TokenValidResponse)
def refresh_session(request : Request, response : Response, db : DatabaseABC = Depends(get_db)):
    """Exchanges a valid refresh-token cookie for a new access + refresh token
    pair (rotation). The old refresh token is revoked server-side."""
    refresh_token = request.cookies.get(REFRESH_COOKIE_NAME)
    if not refresh_token:
        raise token_not_valid_exception
    session = rotate_refresh_token(refresh_token, db)
    set_auth_cookies(response, session["access_token"], session["refresh_token"])
    user = session["user"]
    return TokenValidResponse(
        success=True,
        role=user.role,
        verified=True,
        tag=user.tag)


@router.post("/logout",
             response_description="Revokes the refresh token and clears both auth cookies.")
def logout(request : Request, response : Response):
    revoke_refresh_token(request.cookies.get(REFRESH_COOKIE_NAME))
    clear_auth_cookies(response)
    return {"success": True}
    
@router.post("/verify", response_model=TokenResponse)
def verify_token_by_code(verification: TokenVerificationCode,
                         response: Response,
                         decoded_token: dict = Depends(check_pending_mfa_token), db : DatabaseABC = Depends(get_db)):
    user_tag = decoded_token["tag"]

    if mfa_runtime.is_locked_out(user_tag):
        raise mfa_locked_out

    db_user = db.users.get_user_by_tag(user_tag)
    if db_user is None:
        raise user_blocked

    reverify_email = decoded_token.get("reverify_email", False)
    if db_user.mfa_enabled and not reverify_email:
        # Returning user — TOTP code, straight to a full session.
        # Decrypt the MFA secret
        db_user.mfa_secret = fernet.decrypt(db_user.mfa_secret.encode()).decode()
        totp = pyotp.TOTP(db_user.mfa_secret)
        code_valid = totp.verify(verification.verification_code, valid_window=1)
    else:
        # First login (or periodic email re-verification) — emailed code,
        # proves email ownership only.
        stored_code = mfa_runtime.get_challenge_code(user_tag)
        code_valid = stored_code is not None and secrets.compare_digest(verification.verification_code, stored_code)

    if not code_valid:
        count = mfa_runtime.register_failure(user_tag)
        if count >= MFA_SETTINGS.MFA_MAX_ATTEMPTS:
            raise mfa_locked_out
        raise verification_code_incorrect

    mfa_runtime.reset_attempts(user_tag)

    allowed, user = db.users.is_user_allowed(tag=user_tag)
    if not allowed:
        raise user_blocked

    if reverify_email:
        # The emailed code proved that the user still has access to the
        # registered email address.
        db.users.set_email_verified_at(tag=user_tag, verified_at=get_time_stamp())
        mfa_runtime.clear_challenge(user_tag)

    if db_user.mfa_enabled:
        # Short-lived access token + rotating refresh token, both stored as
        # HttpOnly cookies. The token is also returned in the body for
        # backwards compatibility with older clients.
        db.users.set_last_login(tag=user_tag)
        session = create_session_tokens(user)
        set_auth_cookies(response, session["access_token"], session["refresh_token"])
        return TokenResponse(success=True, token=session["access_token"], verified=True,
                              role=user.role, firstname=user.firstname,
                              lastname=user.lastname, tag=user.tag,
                              mfa_enabled=True)
    else:
        # Email proven — now hand over a token that can ONLY set up MFA.
        mfa_runtime.clear_challenge(user_tag)
        db.users.set_email_verified_at(tag=user_tag, verified_at=get_time_stamp())
        db.users.set_last_login(tag=user_tag)
        jwt_token = create_access_token(
            user.model_dump(), key_subset=["tag"],
            add_dict={"purpose": "mfa_setup"},
            expires_delta=token_settings.expires_after_minutes,
        )
        return TokenResponse(success=True, token=jwt_token, verified=False,
                              mfa_enabled=False)
    

@router.post("/verify222", 
             response_description="Returns a jwt that is verified by a one-time password and is valid for 48 hours.", 
             response_model=TokenResponse)
def verify_token_by_code(verification : TokenVerificationCode,
                         decoded_token: dict = Depends(check_for_verification_code_in_token), db : DatabaseABC = Depends(get_db)):
    """
    Verifies jwt by comparing the verification code that has been sent by mail to the one hidden in the jwt token.
    
    """
    user_tag = decoded_token["tag"]

    if mfa_runtime.is_locked_out(user_tag):
        raise mfa_locked_out

    if verification.verification_code != decoded_token["verification_code"]:
        count = mfa_runtime.register_failure(user_tag)
        if count >= MFA_SETTINGS.MFA_MAX_ATTEMPTS:
            raise mfa_locked_out
        raise verification_code_incorrect

    mfa_runtime.reset(user_tag)

    allowed, user = db.users.is_user_allowed(tag=user_tag)
    if not allowed:
        raise user_blocked

    jwt_token = create_access_token(user.model_dump(), key_subset=["tag"],
                                    add_dict={"verified": True, "verified_at": get_time_stamp()})
    
    return TokenResponse(success=True, token=jwt_token, verified=True,
                          role=user.role, firstname=user.firstname,
                          lastname=user.lastname, tag=user.tag)

