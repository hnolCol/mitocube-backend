import asyncio 
from typing import Dict, List, Tuple
from neo4j import Driver, Result 

from lib.database.abstract.Users import UserABC 

from config.enums.users.roles import UserRolesEnum 
from config.models.user import UserModel, UserModelForRegistration, UserInsertModel

from config.settings.general import get_general_settings 
from config.settings.email import get_email_settings

from services.encryption import create_password_hash 
from services.random_generators import get_random_string 
from services.mail import async_send_email
from lib.cache.user_cache import invalidate_cached_user

GENERAL_SETTINGS = get_general_settings()
EMAIL_SETTINGS = get_email_settings()

def transform_query_result(result):
    "Transforms the result into a list of data."
    return result.data()[0]["query_result"]

class Neo4JUser(UserABC):
    
    def __init__(self, driver : Driver) -> None:
        
        self._driver = driver 
        
        
    def get_new_tag(self) -> str:
        """Generates a new unique tag for a user.

        Returns
        -------
        str
            A new unique tag for a user.
        """
        tag = get_random_string(8)
        while self.exists(tag):
            tag = get_random_string(8)
        return tag
    
    def create_plain_password(self, N = 10) -> str:
        """Creates a random password that can be used as a plain password.
        Parameters
        ----------
        N : int, optional
            The length of the password, by default 10
        Returns
        -------
        str
            A random password.
        """
        return get_random_string(N)
    
    def hash_password(self, password : str) -> str:
        """Creates a password hash using the configured hashing algorithm.

        Parameters
        ----------
        password : str
            The password to be hashed.

        Returns
        -------
        str
            The hashed password.
        """
        if len(password) == 0:
            raise ValueError("Password must not be empty.")
        if len(password) < 10:
            raise ValueError("Password must be at least 10 characters long.")
        return create_password_hash(password)
    
    def _user_with_research_group_tags(self, props : Dict) -> UserModel:
        return UserModel(**props)
    
    def get(self, tag : str) -> UserModel:
        """Returns a user by its tag.

        Parameters
        ----------
        tag : str
            The tag of the user to be returned.

        Returns
        -------
        UserModel
            The user with the given tag.
        """
        query = (
            "MATCH (u:User {tag : $tag}) "
            "OPTIONAL MATCH (u)-[:MEMBER_OF]->(rg:ResearchGroup) "
            "RETURN properties(u) AS props, collect(rg.tag) AS research_group_tags "
        )
        
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.data, tag=tag)
        
        if len(r) == 0: return None 
        return self._user_with_research_group_tags({**r[0]["props"], "research_group_tags" : r[0]["research_group_tags"]})
        
    def get_tags(self, limit: int = None) -> List[str]:
        
        query = (
            "MATCH (u:User) "
            "RETURN u.tag ORDER BY u.created_at "
        )    
        if limit is not None:
            query += "LIMIT $limit"
            
        r = self._driver.execute_query(query,routing_="r",result_transformer_=Result.value, limit = limit)
        return r 
    
    def get_lead_user(self) -> str:
        """Returns the tag of the lead user. The lead user is the first user that is created in the database. This method is used to assign ownership of submissions and genotypes to the lead user if no other user is specified.

        Returns
        -------
        str
            The tag of the lead user.
        """
        query = (
            "MATCH (u:User) "
            "WHERE u.is_lead_admin = True "
            "RETURN u.tag "
        )
        
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value)
        
        if len(r) == 0: return None 
        return r[0]
    
    def get_user_submission_views(self, tag : str, limit : int) -> List[str]:
        "Returns the submissions that have been viewed by the user."
        query = (
            "MATCH (u:User {tag : $user_tag})-[r:VIEWED]->(submission:Submission) "
            "WITH DISTINCT submission ORDER BY submission.created_at DESC "
            "RETURN submission.tag "
        )
        if limit is not None:
            query += "LIMIT $limit"
        
        r = self._driver.execute_query(query, routing_="r", user_tag = tag, limit = limit, result_transformer_=Result.value)
        return r
    
    def check(self, lead_tag: str = None) -> None:
        self._check_user(lead_tag)    
    
    def _check_user(self, lead_tag: str = None) -> None:
        ""
        if self.count() == 0:
            auto_pw = get_random_string(10)
            lead_contact = UserInsertModel(
                password=create_password_hash(auto_pw),
                firstname=GENERAL_SETTINGS.lead_contact_first_name,
                lastname=GENERAL_SETTINGS.lead_contact_last_name,
                email=GENERAL_SETTINGS.lead_contact,
                research_group_tags=[GENERAL_SETTINGS.lead_contact_group],
                institute=GENERAL_SETTINGS.lead_contact_institute,  
                role=UserRolesEnum.ADMIN,
                is_lead_admin=True,
                tag=lead_tag  if lead_tag is not None else self.get_new_tag()
            )
      
            self.insert(user = lead_contact)
            print("Lead user created...")
            asyncio.run(async_send_email(
                            subject="Lead Account Generated",
                            email_to=[lead_contact.email],
                            body={
                                "app_name" : GENERAL_SETTINGS.app_name,
                                "first_name" : GENERAL_SETTINGS.lead_contact_first_name,
                                "password" : auto_pw
                            },
                            template_name=EMAIL_SETTINGS.mail_account_generated_template,
                            include_setting_cc=True))                    
            
    def insert(self, user : UserInsertModel, use_create_at_from_model : bool = False) -> bool:
        "" 
        
        if self.exists(user.tag):
            raise ValueError("User with tag exists already.")
        
        if self.get_user_by_email(user.email) is not None:
            raise ValueError("User with email exists already.")
        
        query = (
            "CREATE (u:User {tag : $tag}) "
            "SET u.firstname = $firstname, u.lastname = $lastname, u.email = $email, u.allow_login = $allow_login, u.role = $role, u.is_lead_admin = $is_lead_admin, u.password = $password, u.s = toLower($firstname + ' ' + $lastname + ' ' + $email) "
        )
        if use_create_at_from_model:
            query += ", u.created_at = $created_at "
        else:
            query += ", u.created_at = timestamp() "
        try:
        
            self._driver.execute_query(query, 
                                       routing_="w", 
                                       firstname=user.firstname, 
                                       lastname=user.lastname, 
                                       email=user.email, 
                                       tag=user.tag, 
                                       allow_login=user.allow_login, 
                                       role=user.role, 
                                       is_lead_admin=user.is_lead_admin, 
                                       password=user.password.get_secret_value(),
                                       created_at=user.created_at if use_create_at_from_model else None)
            
        except Exception as e:
            print("Query inserting resulted in an error " + str(e))
            return False
        return True
        
    def add_user(self, user : UserModelForRegistration):
        ""
        ##check if user exists 
        if self.get_user_by_email(email = user.email) is not None:
            raise ValueError("User with email exists already.")
        
        self.add_users(users = [user])
        
    def add_users(self, users : List[UserModel]):
        """Adds users to the database from a list of users

        Parameters
        ----------
        users : List[UserModel]
            The users to be added using the common pydantic UserModel. 
        """
        user_props = [{"tag" : user.tag, 
                       "props" : {**user.model_dump(exclude=["password"], exclude_none=True),
                                "password" : user.password.get_secret_value(),
                                "s" : " ".join([user.firstname,user.lastname,user.email]).lower()
                        }} for user in users]
                       
        query = (
            "UNWIND $props as user_prop "
            "MERGE (u:User {tag : user_prop.tag}) "
            "ON CREATE "
            "SET u += user_prop.props, u.created_at = timestamp() "
            "ON MATCH "
            "SET u += user_prop.props"
            
        )
        
        self._driver.execute_query(query, props = user_props, routing_="w")
        
        # self.factory.create_multiple_nodes(
        #     NodeLabelModel(cypher_label="u",label="User"), 
        #     nodes = user_nodes)
    
    def block_user_by_tag(self, tag : str) -> bool:
        """Blocks a user. The user is not able to login. 

        Parameters
        ----------
        tag : str
            _description_

        Returns
        -------
        bool
            _description_
        """
        cypher_query = (
            "MATCH (u:User {tag : $tag}) "
            "SET u.allow_login = False "
        )
        try:
            _ = self._driver.execute_query(cypher_query , 
                                        database_="neo4j", 
                                        routing_="w", 
                                        tag = tag)
        except Exception as e:
            print("Query finding resulted in an error " + str(e))
            return False
        invalidate_cached_user(tag)
        return True
    
    def unblock_user_by_tag(self, tag : str) -> bool:
        """Unblocks a user. The user is able to login again.

        Parameters
        ----------
        tag : str
            The tag of the user to unblock.

        Returns
        -------
        bool
            True if the user was unblocked.
        """
        cypher_query = (
            "MATCH (u:User {tag : $tag}) "
            "SET u.allow_login = True "
        )
        try:
            _ = self._driver.execute_query(cypher_query , 
                                        database_="neo4j", 
                                        routing_="w", 
                                        tag = tag)
        except Exception as e:
            print("Query finding resulted in an error " + str(e))
            return False
        invalidate_cached_user(tag)
        return True

    def set_last_login(self, tag : str) -> bool:
        """Stores the time of a successful login for the user.

        Parameters
        ----------
        tag : str
            The tag of the user that logged in.

        Returns
        -------
        bool
            True if the timestamp was stored.
        """
        query = (
            "MATCH (u:User {tag : $tag}) "
            "SET u.last_login = timestamp() "
            "RETURN count(u) AS n "
        )
        try:
            r = self._driver.execute_query(query, database_="neo4j", routing_="w",
                                        tag = tag, result_transformer_ = Result.value)
        except Exception as e:
            print("Query set_last_login resulted in an error " + str(e))
            return False
        invalidate_cached_user(tag)
        return len(r) > 0 and r[0] > 0

    def set_email_verified_at(self, tag : str, verified_at : float | None = None) -> bool:
        """Stores when the user last proved access to their email address.
        Passing None resets the timestamp (sets it to null) so the next login
        requires a new email verification.

        Parameters
        ----------
        tag : str
            The tag of the user.
        verified_at : float, optional
            Epoch milliseconds of the verification. If None, the timestamp
            is removed so the next login requires a fresh verification.

        Returns
        -------
        bool
            True if the timestamp was stored.
        """
        if verified_at is None:
            query = (
                "MATCH (u:User {tag : $tag}) "
                "SET u.email_verified_at = null "
                "RETURN count(u) AS n "
            )
            params = {"tag" : tag}
        else:
            query = (
                "MATCH (u:User {tag : $tag}) "
                "SET u.email_verified_at = $verified_at "
                "RETURN count(u) AS n "
            )
            params = {"tag" : tag, "verified_at" : float(verified_at)}
        try:
            r = self._driver.execute_query(query, database_="neo4j", routing_="w",
                                        **params,
                                        result_transformer_ = Result.value)
        except Exception as e:
            print("Query set_email_verified_at resulted in an error " + str(e))
            return False
        invalidate_cached_user(tag)
        return len(r) > 0 and r[0] > 0

    def ensure_role_at_least(self, tag : str, role : int) -> bool:
        """Raises the user's role to the given role if the current role is lower.
        Existing higher roles (e.g. curator, admin) are never lowered.

        Parameters
        ----------
        tag : str
            The user's tag.
        role : int
            The minimum role the user should have.

        Returns
        -------
        bool
            True if the user's role was raised, False if it was already
            at least the given role.
        """
        query = (
            "MATCH (u:User {tag : $tag}) "
            "WHERE coalesce(u.role, 0) < $role "
            "SET u.role = $role "
            "RETURN u.role "
        )
        try:
            r = self._driver.execute_query(query,
                                        routing_="w",
                                        tag = tag,
                                        role = int(role),
                                        result_transformer_=Result.value)
        except Exception as e:
            print("Query ensure_role_at_least resulted in an error " + str(e))
            return False
        if len(r) > 0:
            invalidate_cached_user(tag)
        return len(r) > 0
    
    def count(self, exclude_inactive : bool = True) -> int:
        ""
        query = "MATCH (u:User) "
    
        if exclude_inactive:
            query += "WHERE u.allow_login = True "
            
        query += "RETURN count(u) "

        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value)
        return r[0]

    def delete_user(self, tag: str) -> bool:
        return super().delete_user(tag)

    def count_by_year(self, year : int) -> int:
        """Counts the users created in the given calendar year."""
        from datetime import datetime, timezone
        year_start_ms = int(datetime(year, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
        year_end_ms = int(datetime(year + 1, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
        query = (
            "MATCH (u:User) "
            "WHERE u.created_at >= $year_start AND u.created_at < $year_end "
            "RETURN count(u) "
        )
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value,
                                       year_start=year_start_ms, year_end=year_end_ms)
        return r[0] if r else 0
    
    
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
        query = (
            "MATCH (u:User {tag : $tag}) "
            "RETURN u.allow_login "
        )
        
        r = self._driver.execute_query(query, routing_="r", result_transformer_=Result.value, tag=tag)
        
        if len(r) == 0: return False 
        return r[0]
    
    def is_user_allowed(self, tag : str) -> Tuple[bool,UserModel|None]:
        ""
        user = self.get_user_by_tag(tag)
        if user is None or not user.allow_login:
            return False, None
        return True, user
    
    def exists(self, tag : str) -> bool:
        """Checks if the tag is associated with a user
        in the database. Use this method to check if a user
        exists. The function ```is_user``` is an alias. 

        Parameters
        ----------
        tag : str
            user tag.

        Returns
        -------
        bool
            If a  user with the given tag exists in the database.
        """
        
        query = "WITH EXISTS {(u:User {tag : $u_tag})} as exists RETURN exists"
        r = self._driver.execute_query(query, routing_="r", u_tag=tag, result_transformer_=Result.value)
       
        return r[0] if len(r) > 0 else False    
        
    
    def is_user(self, tag : str) -> bool:
        """Checks if the tag is associated with a user
        in the database. 

        Parameters
        ----------
        tag : str
            user tag.

        Returns
        -------
        bool
            If a  user with the given tag exists in the database.
        """
        return self.exists(tag)
        
    def get_users(self) -> List[UserModel]:
        """Returns alls user in the database. 

        Returns
        -------
        List[UserModel]
            The user found in the database. 
        """
        query = (
            "MATCH (u:User) "
            "OPTIONAL MATCH (u)-[:MEMBER_OF]->(rg:ResearchGroup) "
            "RETURN properties(u) AS props, collect(rg.tag) AS research_group_tags "
        )
        r = self._driver.execute_query(query,routing_="r",database_="neo4j",result_transformer_= Result.data)
        return [self._user_with_research_group_tags({**ri["props"], "research_group_tags" : ri["research_group_tags"]}) for ri in r]
    
    def get_user_by_email(self, email : str) -> UserModel|None:
        ""
        cypher_query = (
            "MATCH (u:User) "
            "WHERE toLower(u.email) = toLower($email) " #case insensitive comparison.
            "OPTIONAL MATCH (u)-[:MEMBER_OF]->(rg:ResearchGroup) "
            "RETURN properties(u) AS props, collect(rg.tag) AS research_group_tags "
        )
        try:
            u = self._driver.execute_query(cypher_query , 
                                        database_="neo4j", 
                                        routing_="r", 
                                        result_transformer_= Result.data,
                                        email = email
                                        )
        except Exception as e:
            print("Query finding resulted in an error " + str(e))
            return None
        if len(u) == 0: return 
        return self._user_with_research_group_tags({**u[0]["props"], "research_group_tags" : u[0]["research_group_tags"]})

    def get_user_by_tag(self, tag : str) -> UserModel|None:
        """Returns the user by its tag if a user with 
        the tag exists. 

        Parameters
        ----------
        tag : str
            The unique tag that is associated with the user. 

        Returns
        -------
        UserModel|None
            The user or None if the no user was found using the 
            given tag.
        """
        user = self.get_users_by_tags(tags=[tag])
        if len(user) == 0: return None 
        return user[0]
    
    def get_users_by_tags(self, tags : List[str] = None) -> List[UserModel]:
        """Returns a list of users by a list of tags.
        If a user is not in the database, it is simply ignored.

        Parameters
        ----------
        tags : List[str]
            The list of tags to find users for. 

        Returns
        -------
        List[UserModel]
            The list of users found by the tag. If a user is not 
            in the database (e.g. no tag associated with a user)
            then it is simply ignored. 
        """
        if tags is None: return self.get_users()
        query = (
            "MATCH (u:User) "
            "WHERE u.tag in $tags "
            "OPTIONAL MATCH (u)-[:MEMBER_OF]->(rg:ResearchGroup) "
            "RETURN properties(u) AS props, collect(rg.tag) AS research_group_tags "
        )
        
        users = self._driver.execute_query(query,routing_="r",result_transformer_=Result.data, tags=tags)  
        return [self._user_with_research_group_tags({**u["props"], "research_group_tags" : u["research_group_tags"]}) for u in users]
       
        
    
    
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
            List of users tag. The maximum length
            is limit (default 40) but can be smaller if less user match.
        """
        
        query = "MATCH (u:User) "
        conditions = []
        if search_string is not None and len(search_string) > 0:
            conditions.append("u.s CONTAINS toLower($search_string)")
        if roles is not None and len(roles) > 0:
            conditions.append("u.role IN $roles")
        if len(conditions) > 0:
            query += "WHERE " + " AND ".join(conditions) + " "
        query += "RETURN u.tag "
        
        if limit is not None:
            query += "LIMIT $limit"
        try:
            users = self._driver.execute_query(query,
                                        database_="neo4j",
                                        routing_="r",
                                        result_transformer_= Result.value,
                                        search_string= search_string.lower() if search_string is not None else None,
                                        roles = roles,
                                        limit = limit)
        except Exception as e:
            print("Query finding resulted in an error " + str(e))
            return []
        return users
    
    def find_by_submission_scope(self, scope_tags : List[str], search_string : str = None, roles : List[int] = None, limit : int = 40) -> List[str]:
        """Finds users that created or collaborate on at least one submission within the
        given scope tags, filtered like find()."""
        query = "MATCH (u:User) "
        conditions = ["EXISTS { MATCH (u)-[:CREATED|COLLABORATES]->(s:Submission) WHERE s.tag IN $scope_tags }"]
        if search_string is not None and len(search_string) > 0:
            conditions.append("u.s CONTAINS toLower($search_string)")
        if roles is not None and len(roles) > 0:
            conditions.append("u.role IN $roles")
        query += "WHERE " + " AND ".join(conditions) + " "
        query += "RETURN u.tag "
        if limit is not None:
            query += "LIMIT $limit"
        try:
            users = self._driver.execute_query(query,
                                        database_="neo4j",
                                        routing_="r",
                                        result_transformer_= Result.value,
                                        search_string= search_string.lower() if search_string is not None else None,
                                        roles = roles,
                                        scope_tags = scope_tags,
                                        limit = limit)
        except Exception as e:
            print("Query finding resulted in an error " + str(e))
            return []
        return users

    def update(self, tag: str, user_props: Dict) -> bool:
        """Updates properties of a user by tag.

        Parameters
        ----------
        tag : str
            The user's tag.
        user_props : Dict
            Dict of properties to update (e.g. {"password": "<hashed>"}).

        Returns
        -------
        bool
            True if the update succeeded, False otherwise.
        """
        if not self.exists(tag):
            return False
        query = (
            "MATCH (u:User {tag: $tag}) "
            "SET u += $props"
        )
        try:
            self._driver.execute_query(query, routing_="w", tag=tag, props=user_props)
        except Exception as e:
            print("Update failed: " + str(e))
            return False
        invalidate_cached_user(tag)
        return True