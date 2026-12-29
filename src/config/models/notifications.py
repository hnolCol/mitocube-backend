from pydantic import BaseModel, EmailStr, Field
from typing import List, Optional

from config.enums.notifications import NotificationEventsEnum, NotificationRecipientGroupsEnum
from services.random_generators import get_random_string


class NotificationEmailInsertModel(BaseModel):
    """Insert model for a notification email address. The events list defines
    which fixed events the address is subscribed to."""
    email: EmailStr
    events: List[NotificationEventsEnum] = []
    user_tag: Optional[str] = None


class NotificationEmailModel(BaseModel):
    """Response model of a notification email address."""
    tag: str = Field(default_factory=lambda: get_random_string(12))
    email: EmailStr
    events: List[NotificationEventsEnum] = []
    user_tag: Optional[str] = None
    created_at: Optional[float] = None


class NotificationEventTextModel(BaseModel):
    """The configurable subject and body text of a notification event.
    Both may contain placeholders (e.g. {title}, {state}, {url}) that are
    filled with the event context when the notification email is sent.
    recipient_groups defines which user groups (curators, admins, submission
    creator) additionally receive the notification email."""
    event: NotificationEventsEnum
    subject: str
    body: str
    recipient_groups: List[NotificationRecipientGroupsEnum] = []


class NotificationEventTextUpdateModel(BaseModel):
    """Update model for the text of a single notification event."""
    subject: str
    body: str
    recipient_groups: List[NotificationRecipientGroupsEnum] = []
