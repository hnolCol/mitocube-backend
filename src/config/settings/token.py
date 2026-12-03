from datetime import datetime, timedelta
from functools import lru_cache
from typing import Annotated

from pydantic_settings import BaseSettings
from config.settings.env import get_env_file 
from pydantic import SecretStr, Field, BeforeValidator

def _duration_from_hours(value):
    if isinstance(value, str) and value.strip().isdigit():
        return timedelta(hours=int(value.strip()))
    return value

def _duration_from_minutes(value):
    if isinstance(value, str) and value.strip().isdigit():
        return timedelta(minutes=int(value.strip()))
    return value

HoursDuration = Annotated[timedelta, BeforeValidator(_duration_from_hours)]
MinutesDuration = Annotated[timedelta, BeforeValidator(_duration_from_minutes)]

REFRESH_TOKEN_MAX_DAYS = 3

class UserToken(BaseSettings):
    """BaseSettings for a user token"""
    expires_after_hours : HoursDuration = timedelta(hours=48)
    expires_after_minutes : MinutesDuration = timedelta(minutes=15)
    """Lifetime of a verified session access token. Short-lived on purpose:
    the frontend silently renews it via the refresh-token cookie."""
    access_expires_after_minutes : MinutesDuration = timedelta(minutes=15)
    """Lifetime of a refresh token in days. Hard-capped at REFRESH_TOKEN_MAX_DAYS."""
    refresh_expires_after_days : int = REFRESH_TOKEN_MAX_DAYS
    jwt_key : SecretStr = Field(
        ...,
        description="JWT signing key - REQUIRED, no default for security. Generate with: python -m config.secrets.generator --jwt"
    )
    jwt_algorithm : str = "HS256"

    class Config:
        env_file = get_env_file()
        case_sensitive = False
        extra = "ignore"
        


@lru_cache()
def get_user_token_settings():
    return UserToken()


def get_refresh_token_expiry_delta(settings: UserToken | None = None) -> timedelta:
    """Refresh-token lifetime, clamped to the hard maximum of REFRESH_TOKEN_MAX_DAYS."""
    settings = settings or get_user_token_settings()
    return timedelta(days=min(settings.refresh_expires_after_days, REFRESH_TOKEN_MAX_DAYS))


class MFASettings(BaseSettings):
    MFA_MONGO_DB_NAME: str = "mfa_db"
    MFA_MAX_ATTEMPTS: int = 5
    MFA_LOCKOUT_MINUTES: int = 15
    MFA_ENCRYPTION_KEY: SecretStr = Field(
        ...,
        description="MFA encryption key - REQUIRED, no default for security. Generate with: python -m config.secrets.generator --api-key"
        )
    LOGIN_RATE_LIMIT_MAX_ATTEMPTS: int = 10
    LOGIN_RATE_LIMIT_WINDOW_MINUTES: int = 10
    # Comma-separated list of reverse-proxy IPs whose X-Forwarded-For
    # header may be trusted (production runs behind nginx).
    TRUSTED_PROXY_IPS: str = "127.0.0.1,::1"
   
    class Config:
        env_file = get_env_file()
        extra = "ignore"
        case_sensitive = False

def get_mfa_settings() -> MFASettings:
    return MFASettings()