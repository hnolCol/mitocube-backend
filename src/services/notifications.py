from html import escape
from string import Formatter
from typing import Dict

from fastapi import BackgroundTasks

from config.enums.notifications import NotificationEventsEnum
from config.settings.email import get_email_settings
from config.settings.general import get_general_settings
from lib.database.abstract.Database import DatabaseABC

from services.mail import send_email_in_background

EMAIL_SETTINGS = get_email_settings()
GENERAL_SETTINGS = get_general_settings()


class _MissingKeyFormatter(Formatter):
    """Formatter that leaves unknown placeholders empty instead of raising."""

    def get_value(self, key, args, kwargs):
        if isinstance(key, str):
            return kwargs.get(key, "")
        return super().get_value(key, args, kwargs)


def format_notification_text(text: str, context: Dict[str, str]) -> str:
    """Fills the placeholders of a notification text with the event context.
    Unknown placeholders are replaced with an empty string."""
    return _MissingKeyFormatter().vformat(text, (), context)


def notify_subscribers(background_tasks: BackgroundTasks,
                       db: DatabaseABC,
                       event: NotificationEventsEnum,
                       context: Dict[str, str]) -> None:
    """Sends a notification email for the given event to all subscribed
    addresses. The subject and body text come from the per-event text
    configuration (editable by admins); the email is sent in the background
    and never disturbs the triggering request."""
    try:
        emails = db.notification_emails.get_emails_for_event(event)
    except Exception as e:
        print(f"Error when reading notification subscribers for {event}: ", e)
        return

    if not emails:
        return

    try:
        event_text = db.notification_emails.get_event_text(event)
    except Exception as e:
        print(f"Error when reading notification text for {event}: ", e)
        return

    subject = format_notification_text(event_text.subject, context)
    body = escape(format_notification_text(event_text.body, context))

    try:
        send_email_in_background(background_tasks=background_tasks,
                                 subject=f"{GENERAL_SETTINGS.app_name} notification: {subject}",
                                 email_to=emails,
                                 include_setting_cc=False,
                                 body={
                                     "app_name": GENERAL_SETTINGS.app_name,
                                     "text": body,
                                 },
                                 template_name=EMAIL_SETTINGS.mail_notification_template)
    except Exception as e:
        print(f"Error when queueing notification email for {event}: ", e)
