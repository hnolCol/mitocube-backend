from functools import lru_cache

from pydantic import EmailStr
from pydantic import SecretStr
from pydantic import DirectoryPath
from pydantic import Field
from pydantic_settings import BaseSettings
from config.settings.env import get_env_file 

from typing import List, Optional

class Email(BaseSettings):
    """
    Settings to connect to the email server that
    allows the app to send emails to users, but
    also to the maintainers using the cc_email.
    see class CarbonCopyEmailList
    """
    mail_server : str = "mail.ox.gwdg.de"#"mail.privateemail.com"
    mail_port : int = 587
    mail_username: str
    mail_use_tls_ssl: bool = False
    mail_start_tls : bool = True
    mail_default_sender : EmailStr =  "mitocube@age.mpg.de"
    mail_password : SecretStr = Field(
        ...,
        description="Email password - REQUIRED, no default for security. Generate with: python -m config.secrets.generator --password"
    )
    mail_use_crendentials : bool = True
    mail_validate_certs : bool = False
    mail_from_name : str = "MitoCube Support"
    mail_cc : List[EmailStr] = ["h.nolte@age.mpg.de","mitocube@age.mpg.de"] #"dominique.diehl@age.mpg.de", 
    mail_template_dir : DirectoryPath
    mail_verification_template : str = "verification_code.html"
    mail_confirmation_template : str = "email_confirmation.html"
    mail_project_state_template : str = "state_changed.html"
    mail_submission_complete_template : str = "submission_complete.html"
    mail_account_generated_template : str = "account_generated.html"
    mail_account_reset_template : str = "account_reset.html"
    mail_mfa_reset_template : str = "mfa_reset.html"
    mail_proteome_added_template : str = "proteome_added.html"
    mail_deposition_requested_template : str = "deposition_requested.html"
    mail_deposition_complete_template : str = "deposition_complete.html"
    mail_attribute_requested_template : str = "attribute_requested.html"
    mail_attribute_request_reviewed_template : str = "attribute_request_reviewed.html"
    message_collaboration_request_reviewed_template : str = "collaboration_request_reviewed.txt"
    mail_ticket_received_template : str = "ticket_received.html"
    mail_ticket_new_template : str = "ticket_new.html"
    mail_ticket_resolved_template : str = "ticket_resolved.html"
    mail_notification_template : str = "notification.html"

    # in-app notifications (same pattern as the emails, sent as read-only messages;
    # the .txt templates live in mail_template_dir next to the email templates)
    message_sender_tag : str = "mitocube-support"
    message_attribute_request_reviewed_template : str = "attribute_request_reviewed.txt"

    class Config:
        env_file = get_env_file()
        extra = "ignore"
        case_sensitive = False

@lru_cache()
def get_email_settings():
    """Returns the Email Settings"""
    return Email()