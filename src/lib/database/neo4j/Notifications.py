from typing import List

from neo4j import Driver, Result

from lib.database.abstract.Notifications import NotificationEmailsABC

from config.enums.notifications import (
    NotificationEventsEnum,
    NotificationRecipientGroupsEnum,
    NOTIFICATION_EVENT_DEFAULT_SUBJECTS,
    NOTIFICATION_EVENT_DEFAULT_BODIES,
    NOTIFICATION_EVENT_DEFAULT_RECIPIENT_GROUPS,
)
from config.models.notifications import NotificationEmailModel, NotificationEventTextModel


class Neo4JNotificationEmails(NotificationEmailsABC):
    """Handles the notification email subscriptions in the Neo4j database.

    Addresses are stored as NotificationEmail nodes; the fixed events are
    NotificationEvent nodes that are created on demand. An address is
    subscribed to an event via a SUBSCRIBED_TO relationship. The configurable
    subject/body text of an event is stored on the NotificationEvent node."""

    def __init__(self, driver: Driver) -> None:
        self._driver = driver

    def exists(self, tag: str) -> bool:
        query = (
            "WITH EXISTS {(n:NotificationEmail {tag : $tag})} as exists "
            "RETURN exists "
        )
        r = self._driver.execute_query(query, tag=tag, result_transformer_=Result.value)
        return r[0]

    def email_exists(self, email: str) -> bool:
        query = (
            "WITH EXISTS {(n:NotificationEmail {email : $email})} as exists "
            "RETURN exists "
        )
        r = self._driver.execute_query(query, email=email, result_transformer_=Result.value)
        return r[0]

    def insert(self, email: str, events: List[NotificationEventsEnum], user_tag: str = None) -> str:
        from services.random_generators import get_random_string

        tag = get_random_string(12)
        while self.exists(tag):
            tag = get_random_string(12)

        query = (
            "CREATE (n:NotificationEmail {tag: $tag}) "
            "SET n.email = $email, n.user_tag = $user_tag, n.created_at = timestamp() "
            "WITH n "
            "UNWIND COALESCE($events, []) as event "
            "MERGE (e:NotificationEvent {event: event}) "
            "MERGE (n)-[:SUBSCRIBED_TO]->(e) "
            "RETURN n.tag "
        )
        r = self._driver.execute_query(query, tag=tag, email=email, user_tag=user_tag,
                                       events=[event.value for event in events],
                                       result_transformer_=Result.value)
        return r[0]

    def get(self, tag: str) -> NotificationEmailModel:
        query = (
            "MATCH (n:NotificationEmail {tag: $tag}) "
            "OPTIONAL MATCH (n)-[:SUBSCRIBED_TO]->(e:NotificationEvent) "
            "WITH n, collect(DISTINCT e.event) as events "
            "RETURN {tag: n.tag, email: n.email, events: [x IN events WHERE x IS NOT NULL], "
            "user_tag: n.user_tag, created_at: toFloat(n.created_at)} as notification_email"
        )
        r = self._driver.execute_query(query, tag=tag, result_transformer_=Result.value)
        if not r or len(r) == 0:
            raise ValueError(f"Notification email with tag '{tag}' not found")
        return NotificationEmailModel(**r[0])

    def get_all(self) -> List[NotificationEmailModel]:
        query = (
            "MATCH (n:NotificationEmail) "
            "OPTIONAL MATCH (n)-[:SUBSCRIBED_TO]->(e:NotificationEvent) "
            "WITH n, collect(DISTINCT e.event) as events "
            "RETURN {tag: n.tag, email: n.email, events: [x IN events WHERE x IS NOT NULL], "
            "user_tag: n.user_tag, created_at: toFloat(n.created_at)} as notification_email "
            "ORDER BY n.email "
        )
        r = self._driver.execute_query(query, result_transformer_=Result.value)
        return [NotificationEmailModel(**row) for row in r]

    def delete(self, tag: str) -> bool:
        query = (
            "MATCH (n:NotificationEmail {tag: $tag}) "
            "DETACH DELETE n "
            "RETURN count(n) as deleted "
        )
        r = self._driver.execute_query(query, tag=tag, result_transformer_=Result.value)
        return r[0] > 0

    def set_events(self, tag: str, events: List[NotificationEventsEnum]) -> bool:
        if not self.exists(tag):
            raise ValueError(f"Notification email with tag '{tag}' not found")
        query = (
            "MATCH (n:NotificationEmail {tag: $tag}) "
            "OPTIONAL MATCH (n)-[r:SUBSCRIBED_TO]->() "
            "DELETE r "
            "WITH DISTINCT n "
            "UNWIND COALESCE($events, []) as event "
            "MERGE (e:NotificationEvent {event: event}) "
            "MERGE (n)-[:SUBSCRIBED_TO]->(e) "
            "RETURN n.tag "
        )
        self._driver.execute_query(query, tag=tag,
                                   events=[event.value for event in events],
                                   result_transformer_=Result.value)
        return True

    def get_emails_for_event(self, event: NotificationEventsEnum) -> List[str]:
        query = (
            "MATCH (n:NotificationEmail)-[:SUBSCRIBED_TO]->(:NotificationEvent {event: $event}) "
            "RETURN n.email "
        )
        r = self._driver.execute_query(query, event=event.value, result_transformer_=Result.value)
        return r

    def get_event_text(self, event: NotificationEventsEnum) -> NotificationEventTextModel:
        query = (
            "MERGE (e:NotificationEvent {event: $event}) "
            "ON CREATE SET e.subject = $subject, e.body = $body, e.recipient_groups = $recipient_groups "
            "RETURN {event: e.event, subject: e.subject, body: e.body, "
            "recipient_groups: COALESCE(e.recipient_groups, [])} as event_text"
        )
        r = self._driver.execute_query(query, event=event.value,
                                       subject=NOTIFICATION_EVENT_DEFAULT_SUBJECTS[event],
                                       body=NOTIFICATION_EVENT_DEFAULT_BODIES[event],
                                       recipient_groups=[group.value for group in NOTIFICATION_EVENT_DEFAULT_RECIPIENT_GROUPS[event]],
                                       result_transformer_=Result.value)
        return NotificationEventTextModel(**r[0])

    def set_event_text(self, event: NotificationEventsEnum, subject: str, body: str,
                       recipient_groups: List[NotificationRecipientGroupsEnum] = None) -> bool:
        query = (
            "MERGE (e:NotificationEvent {event: $event}) "
            "SET e.subject = $subject, e.body = $body "
            "SET e.recipient_groups = COALESCE($recipient_groups, e.recipient_groups) "
            "RETURN e.event "
        )
        r = self._driver.execute_query(query, event=event.value, subject=subject, body=body,
                                       recipient_groups=[group.value for group in recipient_groups] if recipient_groups is not None else None,
                                       result_transformer_=Result.value)
        return len(r) > 0
