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
