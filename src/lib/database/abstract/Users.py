from __future__ import annotations

from abc import abstractmethod, ABC
from collections import OrderedDict
# from datetime import timedelta
from typing import List, Dict, Optional, Tuple, Literal  # , Any
from deprecated import deprecated

from config.models.user import UserModel, UserModelForRegistration, UserInsertModel
from services.json import read_json


class UserABC(ABC):
    
    
    def _utils_migrate(self, path_to_user_data : str) -> None:
        "Migrate the database to the latest version. This method is called when the database is initialized. It should check if the database is up to date, and if not, it should perform the necessary migrations. This method should be idempotent, meaning that it can be called multiple times without causing any issues."
    
    
        users = read_json(path_to_user_data)
        user_tags = []
        N = 0
        for u in users:
            user_tags.append(u["label"])
            if self.exists(u["label"]):
                print(f"User with tag {u['label']} already exists. Skipping migration for this user.")
                continue
            user_model = UserInsertModel(
                tag = u["label"], 
                      firstname=u["firstname"], 
                      lastname=u["lastname"], 
                      institute=u["institute"], 
                      research_group_tags=[u["research_group"]] if u.get("research_group") else [], 
                      created_at=u["created_on"], 
                      email=u["email"], 
                      password=u["password"], 
                      allow_login=u["allow_login"], 
                      role=u["role"])
            try:
                ok = self.insert(user = user_model, use_create_at_from_model=True)
                if ok:
                    N += 1
            except Exception as e:
                print(f"Error migrating user {u['label']}: {e}")
        
        print(f"Migration of users completed. {N} users have been migrated.")                 
        return user_tags
            
    @abstractmethod 
    def add_user(self, user_props : UserModelForRegistration):
        ""

    @abstractmethod
    def add_users(self, users : List[UserModel]):
        """Adds users to the database from a list of users

        Parameters
        ----------
        users : List[UserModel]
            The users to be added using the common pydantic UserModel. 
        """
    
    @abstractmethod
    def check(self) -> None:
        "Check if users exists, if not create the lead account."
    
    
    @abstractmethod
    def get_tags(self, limit : int) -> List[str]:
        ""
    
    
    @abstractmethod
    def get_lead_user(self) -> str:
        "Returns the tag of the lead user. The lead user is the first user that is created in the database. This method is used to assign ownership of submissions and genotypes to the lead user if no other user is specified."
    

    @abstractmethod
    def block_user_by_tag(self, tag : str) -> bool:
        ""
    
    @abstractmethod
    def unblock_user_by_tag(self, tag : str) -> bool:
        """Unblocks a user so they can login again."""

    @abstractmethod
    def set_last_login(self, tag : str) -> bool:
        """Stores the time of a successful login for the user."""

    @abstractmethod
    def set_email_verified_at(self, tag : str, verified_at : float | None = None) -> bool:
        """Stores when the user last proved access to their email address."""
    
    @abstractmethod
    def count_by_year(self, year : int) -> int:
        """The number of users created in the given calendar year.

        Parameters
        ----------
        year : int
            The calendar year.

        Returns
        -------
        int
            The number of users created in that year.
        """

    @abstractmethod
    def ensure_role_at_least(self, tag : str, role : int) -> bool:
        """Raises the user's role to the given role if the current role is lower.
        Existing higher roles are never lowered."""
    
    @abstractmethod
    def count(self) -> int:
        """The number of users in the database.
        Blocked users are not counted. 
        
        Returns
        -------
        int
            The total number of users. 
        """
    
    def exists(self, tag : str) -> bool:
        return self.is_user(tag)
    
    
    @abstractmethod
    def find(self, search_string : str = None, roles : List[int] = None, limit : int = 40) -> List[str]:
        """Finds user by 'search_string' string. The result is limited to a number of
        users given by 'limit'.

        Parameters
        ----------
        search_string : str
            The query string used to filter the data. If the query is None, all users are returned respecting the limit.
        limit : int, optional
            The maximum of users that should be returned, by default 40

        Returns
        -------
        List[str]
            List of users tags. The maximum length
            is limit (default 40) but can be smaller if less user match.
        """

    @abstractmethod
    def find_by_submission_scope(self, scope_tags : List[str], search_string : str = None, roles : List[int] = None, limit : int = 40) -> List[str]:
        """Finds users that created or collaborate on at least one submission whose tag is
        in scope_tags. Filtered like find().

        Parameters
        ----------
        scope_tags : List[str]
            The submission tags the requesting user has access to.
        search_string : str
            The query string used to filter the data. If None, all matching users are returned respecting the limit.
        roles : List[int]
            Optional user roles to filter for.
        limit : int, optional
            The maximum of users that should be returned, by default 40

        Returns
        -------
        List[str]
            List of user tags.
        """
    
    @abstractmethod
    def get_user_by_email(self, email : str) -> None|UserModel:
        """Returns the user in the database using the database. 

        Parameters
        ----------
        email : str
            The email that is associated with an user.

        Returns
        -------
        None|UserModel
            None if not found otherwise the user. 
        """

    @abstractmethod
    def get_user_by_tag(self, tag : str) -> None|UserModel:
        ""
        
    @abstractmethod
    def get_users_by_tags(self, tags : List[str] = None) -> List[UserModel]:
        """Get all users from the database that match the given tags.
    
        Parameters
        ----------
        tags : List[str]
            The tags associated with users. If the tag is not present in the database
            it is simply ignored. If None, it returns all users in the database, default None

        Returns
        -------
        List[UserModel]
            Users that are associated with the given tags.
            

        Raises
        ------
        Exception
            If the database query resulted in an error. 
        """
        
    @abstractmethod
    def get_user_submission_views(self, tag : str, limit : int = None) -> List[str]:
        "Returns the submissions that have been viewed by the user."
            
    @abstractmethod
    def delete_user(self, tag : str) -> bool:
        "" 
    @abstractmethod
    def insert(self, user : UserInsertModel, use_create_at_from_model : bool = False) -> bool:
        "" 
    
    @abstractmethod 
    def is_user(self, tag : str) -> bool:
        """Checks if a user is associated with the 
        given tag. Use this method to check if a user
        exists. The function ```exists``` is an alias. 

        Parameters
        ----------
        tag : str
            The user tag to test.

        Returns
        -------
        bool
            If the user with the given tag is present.

        Raises
        ------
        Exception
            If the database query resulted in an error. 
        """
    @abstractmethod
    def is_user_active(self, tag: str) -> bool:
        """Checks if a user is active by its tag.

        Parameters
        ----------
        tag : str
            The tag of the user to be checked.

        Returns
        -------
        bool
            If the user is active.
        """


    @abstractmethod
    def update(self, tag : str, user_props : Dict) -> bool:
        """Updates props of the users. 
        All params in the user_props will be updated.
        The tag is not updatable. 

        Parameters
        ----------
        tag : str
            The user tag 
        user_props : Dict
            The props to be updated. 

        Returns
        -------
        bool
            If the update was successful
            
            
        Exception
        ---------
        ValueError
            If the updated email exists already. 
        """