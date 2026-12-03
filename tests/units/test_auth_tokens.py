import time
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from jose import jwt
from pydantic import SecretStr

from config.enums.users.roles import UserRolesEnum
from config.models.user import UserModel
from config.settings.token import REFRESH_TOKEN_MAX_DAYS, get_refresh_token_expiry_delta
from tests.units.conftest import TEST_JWT_KEY

import services.auth_tokens as auth_tokens
from services.auth_tokens import create_session_tokens, rotate_refresh_token


def make_settings(**overrides):
    base = dict(
        access_expires_after_minutes=timedelta(minutes=15),
        refresh_expires_after_days=3,
        jwt_key=SimpleNamespace(get_secret_value=lambda: TEST_JWT_KEY),
        jwt_algorithm="HS256",
    )
    base.update(overrides)
    return SimpleNamespace(**base)


class FakeRevocationStore:
    def __init__(self):
        self.revoked = {}

    def revoke_refresh_token(self, jti, expires_at):
        self.revoked[jti] = expires_at

    def is_refresh_token_revoked(self, jti):
        return jti in self.revoked


class FakeUserDB:
    def __init__(self, user):
        self.user = user

    def get_user_by_tag(self, tag):
        return self.user if self.user is not None and self.user.tag == tag else None


class FakeDB:
    def __init__(self, user):
        self.users = FakeUserDB(user)


def make_user(**overrides):
    base = dict(
        tag="abcdefgh",
        firstname="Test",
        lastname="User",
        email="test.user@age.mpg.de",
        created_at=time.time(),
        password=SecretStr("hashed"),
        role=UserRolesEnum.STANDARD,
        mfa_enabled=True,
        allow_login=True,
    )
    base.update(overrides)
    return UserModel(**base)


@pytest.fixture
def patched(monkeypatch, token_settings):
    """Patch the module-level settings and the revocation store."""
    settings = make_settings()
    monkeypatch.setattr(auth_tokens, "token_settings", settings)
    store = FakeRevocationStore()
    monkeypatch.setattr(auth_tokens, "mfa_runtime", store)
    return settings, store


def decode(token):
    return jwt.decode(token, TEST_JWT_KEY, algorithms=["HS256"])


class TestCreateSessionTokens:
    def test_access_token_is_verified_and_short_lived(self, patched):
        settings, _ = patched
        session = create_session_tokens(make_user())
        claims = decode(session["access_token"])
        assert claims["verified"] is True
        assert claims["tag"] == "abcdefgh"
        lifetime = claims["exp"] - time.time()
        assert 0 < lifetime <= settings.access_expires_after_minutes.total_seconds() + 5

    def test_refresh_token_has_purpose_and_jti(self, patched):
        session = create_session_tokens(make_user())
        claims = decode(session["refresh_token"])
        assert claims["purpose"] == "refresh"
        assert claims["jti"] == session["refresh_jti"]

    def test_refresh_token_never_exceeds_3_days(self, patched):
        settings, _ = patched
        settings.refresh_expires_after_days = 30
        session = create_session_tokens(make_user())
        lifetime = decode(session["refresh_token"])["exp"] - time.time()
        assert lifetime <= REFRESH_TOKEN_MAX_DAYS * 86400 + 5

    def test_expiry_delta_is_clamped_to_max(self):
        assert get_refresh_token_expiry_delta(make_settings(refresh_expires_after_days=30)) == timedelta(days=REFRESH_TOKEN_MAX_DAYS)
        assert get_refresh_token_expiry_delta(make_settings(refresh_expires_after_days=1)) == timedelta(days=1)


class TestRotateRefreshToken:
    def test_rotation_issues_new_pair_and_revokes_old(self, patched):
        _, store = patched
        user = make_user()
        session = create_session_tokens(user)
        rotated = rotate_refresh_token(session["refresh_token"], FakeDB(user))
        assert rotated["access_token"] != session["access_token"]
        assert rotated["refresh_token"] != session["refresh_token"]
        assert rotated["refresh_jti"] != session["refresh_jti"]
        assert store.is_refresh_token_revoked(session["refresh_jti"])
        assert rotated["user"].tag == user.tag

    def test_replayed_refresh_token_is_rejected(self, patched):
        _, store = patched
        user = make_user()
        session = create_session_tokens(user)
        rotate_refresh_token(session["refresh_token"], FakeDB(user))
        with pytest.raises(HTTPException) as e:
            rotate_refresh_token(session["refresh_token"], FakeDB(user))
        assert e.value.status_code == 401

    def test_access_token_cannot_be_used_as_refresh(self, patched):
        user = make_user()
        session = create_session_tokens(user)
        with pytest.raises(HTTPException) as e:
            rotate_refresh_token(session["access_token"], FakeDB(user))
        assert e.value.status_code == 401

    def test_user_without_mfa_is_rejected(self, patched):
        user = make_user(mfa_enabled=False)
        session = create_session_tokens(user)
        with pytest.raises(HTTPException) as e:
            rotate_refresh_token(session["refresh_token"], FakeDB(user))
        assert e.value.status_code == 403

    def test_unknown_user_is_rejected(self, patched):
        user = make_user()
        session = create_session_tokens(user)
        with pytest.raises(HTTPException):
            rotate_refresh_token(session["refresh_token"], FakeDB(None))
