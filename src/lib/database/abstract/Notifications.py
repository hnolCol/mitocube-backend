from __future__ import annotations

from abc import abstractmethod, ABC
from typing import List

from config.enums.notifications import NotificationEventsEnum, NotificationRecipientGroupsEnum
from config.models.notifications import NotificationEmailModel, NotificationEventTextModel


class NotificationEmailsABC(ABC):
    """Abstract class that handles the notification email subscriptions.

    Email addresses are stored independently of the user database; they may
    or may not belong to a registered user. Each address is subscribed to a
    subset of the fixed notification events."""

    @abstractmethod
    def exists(self, tag: str) -> bool:
        """Checks if a notification email with the given tag exists."""

    @abstractmethod
    def email_exists(self, email: str) -> bool:
        """Checks if a notification email address is already subscribed."""

    @abstractmethod
    def insert(self, email: str, events: List[NotificationEventsEnum], user_tag: str = None) -> str:
        """Inserts a new notification email address and returns its tag."""

    @abstractmethod
    def get(self, tag: str) -> NotificationEmailModel:
        """Returns the notification email with the given tag."""

    @abstractmethod
    def get_all(self) -> List[NotificationEmailModel]:
        """Returns all notification email addresses with their event subscriptions."""

    @abstractmethod
    def delete(self, tag: str) -> bool:
        """Deletes the notification email with the given tag."""

    @abstractmethod
    def set_events(self, tag: str, events: List[NotificationEventsEnum]) -> bool:
        """Replaces the event subscriptions of the notification email with the given tag."""

    @abstractmethod
    def get_emails_for_event(self, event: NotificationEventsEnum) -> List[str]:
        """Returns all email addresses subscribed to the given event."""

    @abstractmethod
    def get_event_text(self, event: NotificationEventsEnum) -> NotificationEventTextModel:
        """Returns the subject and body text and the recipient groups of the
        given event, creating the defaults if it was never configured."""

    @abstractmethod
    def set_event_text(self, event: NotificationEventsEnum, subject: str, body: str,
                       recipient_groups: List[NotificationRecipientGroupsEnum] = None) -> bool:
        """Sets the subject and body text and (optionally) the recipient
        groups of the given event."""
