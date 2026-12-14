import time

import pytest
from pydantic import SecretStr

from config.enums.users.roles import UserRolesEnum
from config.models.user import UserModel
from services.date import get_time_stamp
from services.users import is_email_reverification_due
from tests.units.conftest import TEST_JWT_KEY  # noqa: F401  (ensures src on path)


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


class TestIsEmailReverificationDue:
    def test_disabled_when_interval_is_zero(self):
        user = make_user(email_verified_at=None)
        assert is_email_reverification_due(user, 0) is False

    def test_disabled_when_interval_negative(self):
        user = make_user(email_verified_at=None)
        assert is_email_reverification_due(user, -5) is False

    def test_disabled_for_users_without_mfa(self):
        user = make_user(mfa_enabled=False, email_verified_at=None)
        assert is_email_reverification_due(user, 30) is False

    def test_due_when_never_verified(self):
        user = make_user(email_verified_at=None)
        assert is_email_reverification_due(user, 30) is True

    def test_not_due_when_verified_recently(self):
        user = make_user(email_verified_at=get_time_stamp())
        assert is_email_reverification_due(user, 30) is False

    def test_due_when_interval_elapsed(self):
        thirty_one_days_ms = 31 * 86400000
        user = make_user(email_verified_at=get_time_stamp() - thirty_one_days_ms)
        assert is_email_reverification_due(user, 30) is True

    def test_not_due_just_inside_interval(self):
        twenty_nine_days_ms = 29 * 86400000
        user = make_user(email_verified_at=get_time_stamp() - twenty_nine_days_ms)
        assert is_email_reverification_due(user, 30) is False
