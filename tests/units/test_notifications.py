import pytest

from config.enums.notifications import (
    NotificationEventsEnum,
    NOTIFICATION_EVENT_LABELS,
    NOTIFICATION_EVENT_DEFAULT_SUBJECTS,
    NOTIFICATION_EVENT_DEFAULT_BODIES,
)
from config.models.notifications import NotificationEventTextModel
import services.notifications as notifications_service
from services.notifications import format_notification_text, notify_subscribers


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
                body=NOTIFICATION_EVENT_DEFAULT_BODIES[event])
        return self.texts[event]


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


class TestNotificationEvents:

    def test_all_events_have_labels_and_default_texts(self):
        for event in NotificationEventsEnum:
            assert event in NOTIFICATION_EVENT_LABELS
            assert event in NOTIFICATION_EVENT_DEFAULT_SUBJECTS
            assert event in NOTIFICATION_EVENT_DEFAULT_BODIES
