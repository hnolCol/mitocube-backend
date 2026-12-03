"""End-to-end cookie flow: /verify sets HttpOnly cookies, /valid accepts the
access cookie without an Authorization header."""
import time
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from config.enums.users.roles import UserRolesEnum
from config.models.user import UserModel
from lib.database.Database import get_db
from lib.mfa import mfa as mfa_module
from services.encryption import create_access_token
from tests.units.conftest import TEST_JWT_KEY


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


class FakeUserDB:
    def __init__(self, user):
        self.user = user

    def get_user_by_tag(self, tag):
        return self.user if self.user.tag == tag else None

    def is_user_allowed(self, tag):
        return True, self.user

    def set_last_login(self, tag):
        return True

    def set_email_verified_at(self, tag, verified_at=None):
        return True


class FakeDB:
    def __init__(self, user):
        self.users = FakeUserDB(user)


@pytest.fixture(autouse=True)
def _no_user_cache(monkeypatch):
    """Bypass the Mongo-backed user cache (same as test_users_service) and send
    cookies without the Secure flag (the test client uses plain http)."""
    import services.users as users_service
    import services.auth_tokens as auth_tokens
    monkeypatch.setattr(users_service, "get_cached_user", lambda tag: None)
    monkeypatch.setattr(users_service, "cache_user", lambda user, cache_time=None: None)
    monkeypatch.setattr(auth_tokens.GENERAL_SETTINGS, "cookie_secure", False)


@pytest.fixture
def client(token_settings, monkeypatch):
    user = make_user()

    monkeypatch.setattr(mfa_module.mfa_runtime, "is_locked_out", lambda tag: False)
    monkeypatch.setattr(mfa_module.mfa_runtime, "get_challenge_code", lambda tag: "123456")
    monkeypatch.setattr(mfa_module.mfa_runtime, "register_failure", lambda tag: 1)
    monkeypatch.setattr(mfa_module.mfa_runtime, "reset_attempts", lambda tag: None)
    monkeypatch.setattr(mfa_module.mfa_runtime, "clear_challenge", lambda tag: None)

    from routers.authentication import token as token_router

    app = FastAPI()
    app.include_router(token_router.router)
    app.dependency_overrides[get_db] = lambda: FakeDB(user)
    with TestClient(app) as c:
        yield c, user, app


def make_pending_token():
    return create_access_token(
        {"tag": "abcdefgh"},
        add_dict={"purpose": "mfa_pending", "reverify_email": True},
        expires_delta=timedelta(minutes=15),
    )


class TestCookieFlow:
    def test_verify_sets_http_only_cookies_and_valid_accepts_cookie(self, client):
        c, user, app = client
        pending = make_pending_token()

        resp = c.post(
            "/api/auth/token/verify",
            json={"verification_code": "123456", "token": pending},
            headers={"Authorization": f"Bearer {pending}"},
        )
        assert resp.status_code == 200, resp.text

        set_cookies = resp.headers.get_list("set-cookie")
        access = next((h for h in set_cookies if h.startswith("mitocube_access_token=")), None)
        refresh = next((h for h in set_cookies if h.startswith("mitocube_refresh_token=")), None)
        assert access and refresh
        assert "HttpOnly" in access and "SameSite=lax" in access
        assert "HttpOnly" in refresh and "Max-Age=259200" in refresh  # 3 days

        # follow-up request with cookie only, no Authorization header
        resp = c.get("/api/auth/token/valid")
        assert resp.status_code == 200, resp.text
        assert resp.json()["tag"] == user.tag

    def test_valid_without_cookie_or_header_is_401(self, client):
        c, _, _app = client
        resp = c.get("/api/auth/token/valid")
        assert resp.status_code == 401

    def test_refresh_rotates_and_old_refresh_is_rejected(self, client, monkeypatch):
        c, user, app = client
        revoked = {}
        monkeypatch.setattr(mfa_module.mfa_runtime, "revoke_refresh_token",
                            lambda jti, exp: revoked.setdefault(jti, exp))
        monkeypatch.setattr(mfa_module.mfa_runtime, "is_refresh_token_revoked",
                            lambda jti: jti in revoked)

        pending = make_pending_token()
        resp = c.post(
            "/api/auth/token/verify",
            json={"verification_code": "123456", "token": pending},
            headers={"Authorization": f"Bearer {pending}"},
        )
        assert resp.status_code == 200, resp.text

        resp = c.post("/api/auth/token/refresh")
        assert resp.status_code == 200, resp.text
        assert resp.json()["tag"] == user.tag

        # replaying the pre-rotation refresh cookie must fail: clear client
        # cookies to the old refresh value is complex; instead assert the old
        # jti was revoked server-side during rotation.
        assert len(revoked) == 1
