from functools import lru_cache

from pydantic_settings import BaseSettings
from config.settings.env import get_env_file 
from pydantic import EmailStr, DirectoryPath, HttpUrl, model_validator

from typing import List, Optional

class General(BaseSettings):
    """Class model for general settings"""
    app_name : str = "MitoCube"
    version : str = "0.1"
    url : HttpUrl = "https://mitocube.age.mpg.de"
    lead_contact_first_name : str = "Hendrik"
    lead_contact_last_name : str = "Nolte"
    lead_contact_institute : str = "Max Planck Istitute for Biology of Ageing"
    lead_contact_group : str = "Department of Mitochondrial Proteostasis"
    lead_contact : EmailStr = "h.nolte@age.mpg.de"
    description : str = "MitoCube offers protein-centric searches to explore the expression of a protein in all acquired proteomic datasets."
    allowed_email_domains : List[str] = ["@uni-koeln.de","@age.mpg.de","@uni-bonn.de","@instantclue.de"]

    frontend_build : DirectoryPath
    frontend_build_assets : DirectoryPath
    
    require_pi_approval_for_collaboration_requests : bool = False

    explore_tag_search_enabled : bool = False

    ticket_attachment_max_size_mb : int = 10

    """How often (in days) a user must prove access to their registered email
    address again with an emailed code at login. 0 disables the check."""
    email_reverification_interval_days : int = 0

    """Set the Secure flag on auth cookies. If unset, it defaults to whether the
    configured app url uses https (Secure cookies are rejected by browsers on plain
    http). Set explicitly via COOKIE_SECURE to override."""
    cookie_secure : Optional[bool] = None

    """Expose the OpenAPI schema and ReDoc endpoint at /api/doc. Only enable
    in development; production deployments should keep this disabled."""
    docs_enabled : bool = False

    """If True, the submissions explore endpoint additionally accepts ca_tags and
    user_tags filter parameters, the explore search allows searching by
    condition applications and users and the aggregated condition applications
    per explored submission are exposed for the explore view graph. If False,
    tag parameters and the per-submission condition application aggregate are
    rejected."""

    @model_validator(mode="after")
    def _default_cookie_secure_from_url(self):
        """Default the auth-cookie Secure flag to the scheme of the configured app url."""
        if self.cookie_secure is None:
            self.cookie_secure = str(self.url).startswith("https://")
        return self

    class Config:
         env_file = get_env_file()
         case_sensitive = False
         extra = "ignore"



@lru_cache()
def get_general_settings():
    """
    Return General Base Settings using caching 
    (env file is otherwise loaded everytime.)
    """
    return General()
