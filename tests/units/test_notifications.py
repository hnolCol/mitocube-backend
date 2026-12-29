import pytest

from config.enums.notifications import (
    NotificationEventsEnum,
    NotificationRecipientGroupsEnum,
    NOTIFICATION_EVENT_LABELS,
    NOTIFICATION_EVENT_DEFAULT_SUBJECTS,
    NOTIFICATION_EVENT_DEFAULT_BODIES,
    NOTIFICATION_EVENT_DEFAULT_RECIPIENT_GROUPS,
)
from config.models.notifications import NotificationEventTextModel
import services.notifications as notifications_service
from services.notifications import format_notification_text, notify_subscribers, get_group_recipient_emails


class FakeUser:
    def __init__(self, tag, email, role=1):
        self.tag = tag
        self.email = email
        self.role = role


class FakeNotificationDB:
    """Minimal in-memory implementation of the notification email system."""

    def __init__(self, subscriptions=None, texts=None):
        self.subscriptions = subscriptions or {}   # email -> set of events
        self.texts = texts or {}
        self.notification_emails = self

    def get_emails_for_event(self, event):
        return [email for email, events in self.subscriptions.items() if event in events]

    def get_event_text(self, event):
        if event not in self.texts:
            self.texts[event] = NotificationEventTextModel(
                event=event,
                subject=NOTIFICATION_EVENT_DEFAULT_SUBJECTS[event],
                body=NOTIFICATION_EVENT_DEFAULT_BODIES[event],
                recipient_groups=list(NOTIFICATION_EVENT_DEFAULT_RECIPIENT_GROUPS[event]))
        return self.texts[event]


class FakeUsersDB:
    """Minimal user/submission lookups for the recipient group resolution."""

    def __init__(self, users):
        self.users = users  # tag -> FakeUser

    def find(self, search_string=None, roles=None, limit=None):
        return [tag for tag, user in self.users.items()
                if roles is None or user.role in roles]

    def get_users_by_tags(self, tags=None):
        return [self.users.get(tag) for tag in (tags or []) if tag in self.users]

    def get_user_by_tag(self, tag):
        return self.users.get(tag)


class FakeSubmissionsDB:
    def __init__(self, creators):
        self.creators = creators  # submission tag -> creator tag

    def get_creator(self, tag):
        return self.creators.get(tag)


class FakeBackgroundTasks:
    def add_task(self, func, *args, **kwargs):
        pass


class TestFormatNotificationText:

    def test_placeholders_are_filled(self):
        text = format_notification_text("Submission {tag} state changed to {state}",
                                        {"tag": "subm-1", "state": "DONE"})
        assert text == "Submission subm-1 state changed to DONE"

    def test_unknown_placeholder_is_removed(self):
        text = format_notification_text("Hello {name}, {unknown}", {"name": "Bob"})
        assert text == "Hello Bob, "


class TestNotifySubscribers:

    def _notify(self, monkeypatch, db, event, context):
        sent = []

        def fake_send(background_tasks=None, subject=None, email_to=None, cc=None,
                      body=None, template_name=None, include_setting_cc=True):
            sent.append({"subject": subject, "email_to": list(email_to), "body": body,
                         "template_name": template_name})

        monkeypatch.setattr(notifications_service, "send_email_in_background", fake_send)
        notify_subscribers(background_tasks=FakeBackgroundTasks(), db=db,
                           event=event, context=context)
        return sent

    def test_only_subscribed_addresses_are_notified(self, monkeypatch):
        db = FakeNotificationDB(subscriptions={
            "a@example.com": {NotificationEventsEnum.SUBMISSION_DONE},
            "b@example.com": {NotificationEventsEnum.SUBMISSION_STATE_CHANGE},
        })
        sent = self._notify(monkeypatch, db, NotificationEventsEnum.SUBMISSION_DONE,
                            {"tag": "subm-1", "title": "My project", "user": "Alice",
                             "url": "http://localhost/submissions/subm-1"})
        assert len(sent) == 1
        assert sent[0]["email_to"] == ["a@example.com"]
        assert "My project" in sent[0]["body"]["text"]
        assert "subm-1" in sent[0]["subject"]

    def test_no_subscribers_sends_nothing(self, monkeypatch):
        sent = self._notify(monkeypatch, FakeNotificationDB(),
                            NotificationEventsEnum.SUBMISSION_DONE, {})
        assert sent == []

    def test_configured_text_overrides_default(self, monkeypatch):
        db = FakeNotificationDB(subscriptions={"a@example.com": {NotificationEventsEnum.SUBMISSION_STATE_CHANGE}},
                               texts={NotificationEventsEnum.SUBMISSION_STATE_CHANGE: NotificationEventTextModel(
                                   event=NotificationEventsEnum.SUBMISSION_STATE_CHANGE,
                                   subject="custom {tag}",
                                   body="custom body {tag}")})
        sent = self._notify(monkeypatch, db, NotificationEventsEnum.SUBMISSION_STATE_CHANGE,
                            {"tag": "subm-1"})
        assert len(sent) == 1
        assert sent[0]["subject"].endswith("custom subm-1")
        assert sent[0]["body"]["text"] == "custom body subm-1"

    def test_db_errors_do_not_raise(self, monkeypatch):
        class BrokenDB:
            def get_emails_for_event(self, event):
                raise RuntimeError("db down")

        sent = self._notify(monkeypatch, BrokenDB(),
                            NotificationEventsEnum.SUBMISSION_DONE, {})
        assert sent == []

    def test_body_html_is_escaped(self, monkeypatch):
        db = FakeNotificationDB(subscriptions={"a@example.com": {NotificationEventsEnum.SUBMISSION_DONE}})
        sent = self._notify(monkeypatch, db, NotificationEventsEnum.SUBMISSION_DONE,
                            {"tag": "subm-1", "title": "<script>alert(1)</script>",
                             "user": "Alice", "url": "http://localhost/submissions/subm-1"})
        assert len(sent) == 1
        assert "<script>" not in sent[0]["body"]["text"]
        assert "&lt;script&gt;" in sent[0]["body"]["text"]
        assert "http://localhost/submissions/subm-1" in sent[0]["body"]["text"]

    def test_recipient_groups_receive_the_email(self, monkeypatch):
        users_db = FakeUsersDB({
            "cur-1": FakeUser("cur-1", "curator@example.com", role=3),
            "adm-1": FakeUser("adm-1", "admin@example.com", role=4),
            "std-1": FakeUser("std-1", "standard@example.com", role=1),
            "creator-1": FakeUser("creator-1", "creator@example.com", role=1),
        })
        db = FakeNotificationDB(subscriptions={"a@example.com": {NotificationEventsEnum.SUBMISSION_STATE_CHANGE}})
        db.users = users_db
        db.submissions = FakeSubmissionsDB({"subm-1": "creator-1"})
        db.texts[NotificationEventsEnum.SUBMISSION_STATE_CHANGE] = NotificationEventTextModel(
            event=NotificationEventsEnum.SUBMISSION_STATE_CHANGE,
            subject="changed",
            body="changed",
            recipient_groups=[NotificationRecipientGroupsEnum.CURATORS,
                              NotificationRecipientGroupsEnum.CREATOR])
        sent = self._notify(monkeypatch, db, NotificationEventsEnum.SUBMISSION_STATE_CHANGE,
                            {"tag": "subm-1", "title": "T", "state": "DONE",
                             "url": "http://localhost/submissions/subm-1"})
        assert len(sent) == 1
        assert set(sent[0]["email_to"]) == {"a@example.com", "curator@example.com",
                                            "admin@example.com", "creator@example.com"}

    def test_admin_group_receives_the_email(self, monkeypatch):
        db = FakeNotificationDB()
        db.users = FakeUsersDB({
            "cur-1": FakeUser("cur-1", "curator@example.com", role=3),
            "adm-1": FakeUser("adm-1", "admin@example.com", role=4),
        })
        db.texts[NotificationEventsEnum.SUBMISSION_DONE] = NotificationEventTextModel(
            event=NotificationEventsEnum.SUBMISSION_DONE,
            subject="done", body="done",
            recipient_groups=[NotificationRecipientGroupsEnum.ADMINS])
        sent = self._notify(monkeypatch, db, NotificationEventsEnum.SUBMISSION_DONE, {"tag": "subm-1"})
        assert len(sent) == 1
        assert sent[0]["email_to"] == ["admin@example.com"]


class TestGroupRecipients:

    def test_curators_admins_and_creator_are_resolved(self):
        db = FakeUsersDB({
            "cur-1": FakeUser("cur-1", "curator@example.com", role=3),
            "adm-1": FakeUser("adm-1", "admin@example.com", role=4),
            "std-1": FakeUser("std-1", "standard@example.com", role=1),
            "creator-1": FakeUser("creator-1", "creator@example.com", role=1),
        })
        class DBWithUsers:
            users = None
            submissions = None
        wrapped = DBWithUsers()
        wrapped.users = db
        wrapped.submissions = FakeSubmissionsDB({"subm-1": "creator-1"})
        emails = get_group_recipient_emails(wrapped,
                                            [NotificationRecipientGroupsEnum.CURATORS,
                                             NotificationRecipientGroupsEnum.ADMINS,
                                             NotificationRecipientGroupsEnum.CREATOR],
                                            {"tag": "subm-1"})
        assert set(emails) == {"curator@example.com", "admin@example.com", "creator@example.com"}

    def test_creator_without_submission_tag_is_skipped(self):
        db = FakeUsersDB({"creator-1": FakeUser("creator-1", "creator@example.com")})
        db.submissions = FakeSubmissionsDB({"subm-1": "creator-1"})
        emails = get_group_recipient_emails(db, [NotificationRecipientGroupsEnum.CREATOR], {})
        assert emails == []

    def test_group_db_errors_do_not_raise(self):
        class BrokenDB:
            class users:
                @staticmethod
                def find(search_string=None, roles=None, limit=None):
                    raise RuntimeError("db down")
            class submissions:
                @staticmethod
                def get_creator(tag):
                    raise RuntimeError("db down")

        emails = get_group_recipient_emails(BrokenDB(),
                                            [NotificationRecipientGroupsEnum.CURATORS,
                                             NotificationRecipientGroupsEnum.CREATOR],
                                            {"tag": "subm-1"})
        assert emails == []


class TestNotificationEvents:

    def test_all_events_have_labels_and_default_texts(self):
        for event in NotificationEventsEnum:
            assert event in NOTIFICATION_EVENT_LABELS
            assert event in NOTIFICATION_EVENT_DEFAULT_SUBJECTS
            assert event in NOTIFICATION_EVENT_DEFAULT_BODIES
