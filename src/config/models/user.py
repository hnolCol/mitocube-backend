from pydantic import BaseModel 
from pydantic import Field
from pydantic import EmailStr 
from pydantic import SecretStr
from pydantic import field_validator

from typing import List, Optional
import time 

from config.settings.general import get_general_settings
from config.enums.users.roles import UserRolesEnum
from services.random_generators import get_random_string
from services.enums import get_inversed_enum_as_dict
from services.date import get_time_stamp
import time 

GENERAL_SETTINGS = get_general_settings()


class BasicUser(BaseModel):
    """The very basic user information"""
    #label : str = Field(...,min_length=8,max_length=8,default_factory=lambda : get_random_string(8))
    tag : str = Field(...,min_length=8,max_length=8,default_factory=lambda : get_random_string(8))
    firstname : str 
    lastname : str 
    institute :  Optional[str] = None 
    research_group_tags : List[str] = []
    created_at : float

class BasicUserWithEmail(BasicUser):
    """
    """
    email : EmailStr 
    @field_validator("email")
    def check_email_domain(cls, v: EmailStr) -> EmailStr:
        """Checks if email domain is allowed"""
        if not any(v.endswith(email_domain) for email_domain in GENERAL_SETTINGS.allowed_email_domains):
            raise ValueError("Email adresses must end with an allowed domain. Please contact your administrator.")
        return v 

class UserModel(BasicUserWithEmail):
    """BaseModel for a user"""
    
    updated_at : float = None
    expires_after : float = None
    password : SecretStr = None
    allow_login : bool = True 
    role : UserRolesEnum = UserRolesEnum.STANDARD
    is_lead_admin : bool = False
    mfa_secret: str | None = None
    mfa_enabled: bool = False
    last_login : Optional[float] = None
    email_verified_at : Optional[float] = None
    #salt : str = None


    
class UserModelForRegistration(BasicUserWithEmail):
    """"""
    password : SecretStr = Field(default_factory=lambda : get_random_string(10)) #generate a random password upon generation, will be send via email to user
    role : UserRolesEnum = UserRolesEnum.STANDARD

    @field_validator("role",mode="before")
    def validate_role(v : str):
        """From a post request"""
        return int(v)


class UserInsertModel(BaseModel):
    """BaseModel for inserting a user into the database."""
    tag : str 
    firstname : str 
    lastname : str 
    institute : Optional[str] = None  
    research_group_tags : List[str] = Field(..., min_length=1)  
    email : EmailStr 
    expires_after : float = None
    password : SecretStr 
    allow_login : bool = True 
    role : UserRolesEnum = UserRolesEnum.STANDARD
    is_lead_admin : bool = False
    created_at : Optional[float] = None
    #salt : str = None 
    
    
class UserCreateModel(BaseModel):
    """BaseModel for creating a user in the database."""
    firstname : str 
    lastname : str 
    institute : Optional[str] = None 
    research_group_tags : List[str] = Field(..., min_length=1)  
    email : EmailStr 
    role : UserRolesEnum = UserRolesEnum.STANDARD
    allow_login : bool = True 
    #salt : str = None




class UserModelForUpdate(BaseModel):
    """"""
    label : str = Field(...,min_length=8, max_length=8)
    firstname : str 
    lastname : str 
    institute : str 
    research_group_tags : List[str] = Field(..., min_length=1)
    role : UserRolesEnum
    updated_on : float = Field(default_factory=get_time_stamp)


class AdminUserView(BasicUser):
    """"""
    #id : int
    email : EmailStr 
    allow_login : bool
    role : UserRolesEnum
    mfa_enabled : bool = False
    last_login : Optional[float] = None
    email_verified_at : Optional[float] = None

class UsersAdminResponse(BaseModel):
    """API Admin Response"""
    users : List[AdminUserView]
    roles : dict = Field(default_factory=lambda : get_inversed_enum_as_dict(UserRolesEnum))

class PublicUser(BaseModel):
    """
    Public BaseModel for a UserModel. 
    Public indicates user info to be seen by other users.
    To distinguish them, the API deadend for those is /api/collaborators
    while api/users is restricted to admin rights. 
    """
    tag : str = None
    firstname : str
    lastname : str 
    institute : Optional[str] = None
    research_group_tags : List[str] = []
    email : EmailStr
    created_at : float 

class CollaboratorsResponseModel(BaseModel):
    """Collaborators Model"""
    users : List[PublicUser]


class UseRoleReponseModel(BaseModel):
    """The user roles response model."""
    roles : dict = Field(default_factory=lambda : get_inversed_enum_as_dict(UserRolesEnum))


class UserLabel(BaseModel):
    """"""
    label : str = Field(...,min_length=8,max_length=8)

