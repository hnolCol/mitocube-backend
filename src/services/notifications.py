from html import escape
from string import Formatter
from typing import Dict, List

from fastapi import BackgroundTasks

from config.enums.notifications import NotificationEventsEnum, NotificationRecipientGroupsEnum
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


def get_group_recipient_emails(db: DatabaseABC,
                               groups: List[NotificationRecipientGroupsEnum],
                               context: Dict[str, str]) -> List[str]:
    """Returns the email addresses of all users in the given recipient groups.
    The 'creator' group resolves the creator of the affected submission; its
    tag is taken from the context placeholder {tag}. Errors in a single group
    never break the notification."""
    emails = []
    if NotificationRecipientGroupsEnum.CURATORS in groups:
        try:
            user_tags = db.users.find(roles=[3, 4], limit=None)  # curator and above
            emails += [user.email for user in db.users.get_users_by_tags(tags=user_tags) if user is not None]
        except Exception as e:
            print("Error when resolving curator notification recipients: ", e)
    if NotificationRecipientGroupsEnum.ADMINS in groups:
        try:
            user_tags = db.users.find(roles=[4], limit=None)
            emails += [user.email for user in db.users.get_users_by_tags(tags=user_tags) if user is not None]
        except Exception as e:
            print("Error when resolving admin notification recipients: ", e)
    if NotificationRecipientGroupsEnum.CREATOR in groups:
        submission_tag = context.get("tag")
        if submission_tag:
            try:
                creator_tag = db.submissions.get_creator(tag=submission_tag)
                creator = db.users.get_user_by_tag(tag=creator_tag) if creator_tag else None
                if creator is not None:
                    emails.append(creator.email)
            except Exception as e:
                print("Error when resolving creator notification recipient: ", e)
    return emails


def notify_subscribers(background_tasks: BackgroundTasks,
                       db: DatabaseABC,
                       event: NotificationEventsEnum,
                       context: Dict[str, str]) -> None:
    """Sends a notification email for the given event to all subscribed
    addresses plus the configured recipient groups (curators, admins,
    submission creator). The subject and body text come from the per-event
    text configuration (editable by admins); the email is sent in the
    background and never disturbs the triggering request."""
    try:
        event_text = db.notification_emails.get_event_text(event)
    except Exception as e:
        print(f"Error when reading notification text for {event}: ", e)
        return

    try:
        emails = list(set(db.notification_emails.get_emails_for_event(event) +
                          get_group_recipient_emails(db, event_text.recipient_groups, context)))
    except Exception as e:
        print(f"Error when reading notification subscribers for {event}: ", e)
        return

    if not emails:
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
