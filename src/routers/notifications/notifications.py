from typing import Dict, List

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException

from lib.database.Database import get_db
from lib.database.abstract.Database import DatabaseABC

from config.enums.notifications import (
    NotificationEventsEnum,
    NOTIFICATION_EVENT_LABELS,
)
from config.models.notifications import (
    NotificationEmailInsertModel,
    NotificationEmailModel,
    NotificationEventTextModel,
    NotificationEventTextUpdateModel,
)
from services.users import is_user_admin, get_user_from_token
from config.models.user import UserModel


router = APIRouter(dependencies=[Depends(is_user_admin)],
                   prefix="/api/notifications",
                   tags=["Notifications"])


@router.get("/emails")
def get_notification_emails(user: UserModel = Depends(get_user_from_token),
                            db: DatabaseABC = Depends(get_db)) -> List[NotificationEmailModel]:
    """Returns all notification email addresses with their event subscriptions.
    Requires admin rights."""
    return db.notification_emails.get_all()


@router.post("/emails")
def insert_notification_email(notification_email: NotificationEmailInsertModel,
                              user: UserModel = Depends(is_user_admin),
                              db: DatabaseABC = Depends(get_db)) -> NotificationEmailModel:
    """Adds a new notification email address. Requires admin rights."""
    if db.notification_emails.email_exists(notification_email.email):
        raise HTTPException(status_code=409, detail="The email address is already subscribed.")
    tag = db.notification_emails.insert(email=notification_email.email,
                                        events=notification_email.events,
                                        user_tag=user.tag)
    return db.notification_emails.get(tag=tag)


@router.put("/emails/{tag}")
def update_notification_email_events(tag: str,
                                     events: List[NotificationEventsEnum],
                                     user: UserModel = Depends(is_user_admin),
                                     db: DatabaseABC = Depends(get_db)) -> NotificationEmailModel:
    """Replaces the event subscriptions of a notification email address.
    Requires admin rights."""
    if not db.notification_emails.exists(tag=tag):
        raise HTTPException(status_code=404, detail="Notification email not found.")
    db.notification_emails.set_events(tag=tag, events=events)
    return db.notification_emails.get(tag=tag)


@router.delete("/emails/{tag}")
def delete_notification_email(tag: str,
                              user: UserModel = Depends(is_user_admin),
                              db: DatabaseABC = Depends(get_db)) -> bool:
    """Deletes a notification email address. Requires admin rights."""
    if not db.notification_emails.exists(tag=tag):
        raise HTTPException(status_code=404, detail="Notification email not found.")
    return db.notification_emails.delete(tag=tag)


@router.get("/events")
def get_notification_events(user: UserModel = Depends(get_user_from_token),
                            db: DatabaseABC = Depends(get_db)) -> List[Dict]:
    """Returns the fixed set of notification events with their labels.
    Requires admin rights."""
    return [{"event": event.value, "label": label}
            for event, label in NOTIFICATION_EVENT_LABELS.items()]


@router.get("/events/text")
def get_notification_event_texts(user: UserModel = Depends(get_user_from_token),
                                 db: DatabaseABC = Depends(get_db)) -> List[NotificationEventTextModel]:
    """Returns the configurable subject and body text of every notification
    event, creating the default text on first use. Requires admin rights."""
    return [db.notification_emails.get_event_text(event) for event in NotificationEventsEnum]


@router.put("/events/{event}/text")
def update_notification_event_text(event: NotificationEventsEnum,
                                   text: NotificationEventTextUpdateModel,
                                   user: UserModel = Depends(is_user_admin),
                                   db: DatabaseABC = Depends(get_db)) -> NotificationEventTextModel:
    """Updates the subject and body text and the recipient groups of a single
    notification event. Recipient groups (curators, admins, submission
    creator) receive the notification email in addition to the subscribed
    addresses. Requires admin rights."""
    db.notification_emails.set_event_text(event=event, subject=text.subject, body=text.body,
                                          recipient_groups=text.recipient_groups)
    return db.notification_emails.get_event_text(event)
