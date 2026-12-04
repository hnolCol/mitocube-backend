from config.settings.general import General
from tests.units.conftest import TEST_JWT_KEY  # noqa: F401  (ensures src on path)


class TestCookieSecureDefault:
    def test_https_url_sets_secure_cookies(self):
        g = General(url="https://mitocube.age.mpg.de")
        assert g.cookie_secure is True

    def test_http_url_disables_secure_cookies(self):
        g = General(url="http://localhost:3000")
        assert g.cookie_secure is False

    def test_explicit_setting_overrides_url_scheme(self):
        g = General(url="https://mitocube.age.mpg.de", cookie_secure=False)
        assert g.cookie_secure is False
        g = General(url="http://localhost:3000", cookie_secure=True)
        assert g.cookie_secure is True


class TestCookieSameSite:
    def test_samesite_none_when_secure(self, monkeypatch):
        from fastapi import Response
        import services.auth_tokens as auth_tokens
        monkeypatch.setattr(auth_tokens.GENERAL_SETTINGS, "cookie_secure", True)
        r = Response()
        auth_tokens.set_auth_cookies(r, "A", "R")
        headers = r.headers.getlist("set-cookie")
        assert headers and all("samesite=none" in h.lower() and "Secure" in h for h in headers)

    def test_samesite_lax_on_plain_http(self, monkeypatch):
        from fastapi import Response
        import services.auth_tokens as auth_tokens
        monkeypatch.setattr(auth_tokens.GENERAL_SETTINGS, "cookie_secure", False)
        r = Response()
        auth_tokens.set_auth_cookies(r, "A", "R")
        headers = r.headers.getlist("set-cookie")
        assert headers and all("samesite=lax" in h.lower() and "Secure" not in h for h in headers)
