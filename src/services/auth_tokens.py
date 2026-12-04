"""HttpOnly-cookie session tokens.

Verified sessions are kept in two HttpOnly cookies (never readable from
JavaScript): a short-lived access token and a long-lived refresh token
(hard-capped at REFRESH_TOKEN_MAX_DAYS). The refresh token is rotated on
every use and its jti is revoked server-side, so a stolen refresh token
stops working after the next legitimate refresh or logout.
"""
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import Response
from jose import jwt

from config.models.user import UserModel
from config.settings.general import get_general_settings
from config.settings.token import (
    get_refresh_token_expiry_delta,
    get_user_token_settings,
)
from lib.database.abstract.Database import DatabaseABC
from lib.mfa.mfa import mfa_runtime
from services.date import get_current_datetime, get_time_stamp
from services.encryption import create_access_token, decode_token
from services.users import check_user_allowed
from config.exceptions.HTTPExceptions import mfa_required, token_not_valid_exception

ACCESS_COOKIE_NAME = "mitocube_access_token"
REFRESH_COOKIE_NAME = "mitocube_refresh_token"

GENERAL_SETTINGS = get_general_settings()
token_settings = get_user_token_settings()


def _cookie_kwargs(max_age_seconds: int) -> dict:
    secure = GENERAL_SETTINGS.cookie_secure
    return {
        "httponly": True,
        "secure": secure,
        # Safari/WebKit can drop SameSite=Lax cookies on XHR responses even
        # first-party over https, while Chrome accepts them. SameSite=None
        # requires Secure, so use it only on https; on plain http dev use Lax.
        "samesite": "none" if secure else "lax",
        "path": "/",
        "max_age": max_age_seconds,
    }


def set_auth_cookies(response: Response, access_token: str, refresh_token: str) -> None:
    """Sets the access and refresh token as HttpOnly cookies on the response."""
    response.set_cookie(
        ACCESS_COOKIE_NAME, access_token,
        **_cookie_kwargs(int(token_settings.access_expires_after_minutes.total_seconds())),
    )
    refresh_delta = get_refresh_token_expiry_delta(token_settings)
    response.set_cookie(
        REFRESH_COOKIE_NAME, refresh_token,
        **_cookie_kwargs(int(refresh_delta.total_seconds())),
    )


def clear_auth_cookies(response: Response) -> None:
    """Expires both auth cookies (used on logout)."""
    response.delete_cookie(ACCESS_COOKIE_NAME, path="/")
    response.delete_cookie(REFRESH_COOKIE_NAME, path="/")


def create_session_tokens(user: UserModel) -> dict:
    """Creates a fresh access + refresh token pair for a verified session.

    Returns the tokens plus the refresh jti (for revocation) and both
    expiry deltas.
    """
    access_token = create_access_token(
        user.model_dump(), key_subset=["tag"],
        add_dict={"verified": True, "verified_at": get_time_stamp()},
        expires_delta=token_settings.access_expires_after_minutes,
    )
    refresh_delta = get_refresh_token_expiry_delta(token_settings)
    jti = secrets.token_urlsafe(32)
    refresh_token = jwt.encode(
        {
            "tag": user.tag,
            "purpose": "refresh",
            "jti": jti,
            "exp": get_current_datetime() + refresh_delta,
        },
        token_settings.jwt_key.get_secret_value(),
        algorithm=token_settings.jwt_algorithm,
    )
    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "refresh_jti": jti,
        "refresh_expires_delta": refresh_delta,
    }


def _decode_refresh_token(refresh_token: str) -> dict:
    """Decodes a refresh-token cookie value and enforces its purpose."""
    decoded = decode_token(refresh_token)
    if decoded.get("purpose") != "refresh" or "jti" not in decoded:
        raise token_not_valid_exception
    return decoded


def rotate_refresh_token(refresh_token: str, db: DatabaseABC) -> dict:
    """Validates the refresh cookie, revokes it and issues a new token pair.

    Raises 401 for missing/invalid/expired/revoked refresh tokens and 403
    when the owner no longer has MFA enabled.
    """
    decoded = _decode_refresh_token(refresh_token)
    if mfa_runtime.is_refresh_token_revoked(decoded["jti"]):
        raise token_not_valid_exception

    user = check_user_allowed(db.users.get_user_by_tag(tag=decoded["tag"]) is not None,
                              db.users.get_user_by_tag(tag=decoded["tag"]))
    if not user.mfa_enabled:
        raise mfa_required

    expires_at = datetime.fromtimestamp(decoded["exp"], tz=timezone.utc)
    mfa_runtime.revoke_refresh_token(decoded["jti"], expires_at)
    session = create_session_tokens(user)
    session["user"] = user
    return session


def revoke_refresh_token(refresh_token: str | None) -> None:
    """Revokes the refresh token carried in a cookie value, if any. Used on logout."""
    if not refresh_token:
        return
    try:
        decoded = _decode_refresh_token(refresh_token)
    except Exception:
        return
    expires_at = datetime.fromtimestamp(decoded["exp"], tz=timezone.utc)
    mfa_runtime.revoke_refresh_token(decoded["jti"], expires_at)
