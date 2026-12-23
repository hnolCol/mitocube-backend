from enum import Enum
from typing import Dict


class NotificationEventsEnum(str, Enum):
    """
    The fixed set of notification events that subscribed email
    addresses can be ticked on/off for in the admin area.
    """
    SUBMISSION_DONE = "submission_done"
    SUBMISSION_STATE_CHANGE = "submission_state_change"
    SAMPLE_PROCESSING_STATE_CHANGE = "sample_processing_state_change"
    SAMPLE_CONDITION_APPLICATIONS_CHANGE = "sample_condition_applications_change"


NOTIFICATION_EVENT_LABELS: Dict[NotificationEventsEnum, str] = {
    NotificationEventsEnum.SUBMISSION_DONE: "Submission Done",
    NotificationEventsEnum.SUBMISSION_STATE_CHANGE: "Submission State Change",
    NotificationEventsEnum.SAMPLE_PROCESSING_STATE_CHANGE: "Sample Processing State Change",
    NotificationEventsEnum.SAMPLE_CONDITION_APPLICATIONS_CHANGE: "Sample Condition Applications Change",
}

# default subject and body texts; both may contain placeholders such as
# {title}, {tag}, {state}, {url} that are filled with the event context.
# admins can override these texts per event via the notifications admin page.
NOTIFICATION_EVENT_DEFAULT_SUBJECTS: Dict[NotificationEventsEnum, str] = {
    NotificationEventsEnum.SUBMISSION_DONE: "New submission {tag}",
    NotificationEventsEnum.SUBMISSION_STATE_CHANGE: "Submission {tag} state changed to {state}",
    NotificationEventsEnum.SAMPLE_PROCESSING_STATE_CHANGE: "Sample processing state changed to {state}",
    NotificationEventsEnum.SAMPLE_CONDITION_APPLICATIONS_CHANGE: "Condition applications of submission {tag} changed",
}

NOTIFICATION_EVENT_DEFAULT_BODIES: Dict[NotificationEventsEnum, str] = {
    NotificationEventsEnum.SUBMISSION_DONE: (
        "A new submission was created.\n"
        "Title: {title}\n"
        "Tag: {tag}\n"
        "Submitted by: {user}\n"
        "URL: {url}"
    ),
    NotificationEventsEnum.SUBMISSION_STATE_CHANGE: (
        "The state of submission {title} ({tag}) changed to {state}.\n"
        "URL: {url}"
    ),
    NotificationEventsEnum.SAMPLE_PROCESSING_STATE_CHANGE: (
        "The processing state of sample(s) {sample_tag} of submission {tag} changed to {state}.\n"
        "URL: {url}"
    ),
    NotificationEventsEnum.SAMPLE_CONDITION_APPLICATIONS_CHANGE: (
        "The condition applications of submission {title} ({tag}) were updated.\n"
        "URL: {url}"
    ),
}
