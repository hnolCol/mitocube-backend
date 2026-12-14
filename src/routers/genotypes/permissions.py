from fastapi import APIRouter, Depends, BackgroundTasks, HTTPException, Query
from lib.database.Database import get_db
from lib.database.abstract.Database import DatabaseABC
from config.models.user import UserModel
from config.models.permissions import PermissionResponseModel 
from config.enums.users.roles import UserRolesEnum
from services.users import get_user_from_token
from typing import List, Dict


router = APIRouter(dependencies=[Depends(get_user_from_token)],
    prefix="/api/genotypes",
    tags=["Permissions"],
)

# permission for genotype for user: edit/delete for group curators and above (delete is
# further restricted per genotype: only unconnected genotypes of their own groups, admins
# can delete any), everyone can create 
@router.get("/permissions")
def get_permissions( user: UserModel = Depends(get_user_from_token)) -> PermissionResponseModel:

    return PermissionResponseModel(user_tag = user.tag, 
                                   role = user.role, 
                                   insert = user.role >= UserRolesEnum.STANDARD, 
                                   delete = user.role >= UserRolesEnum.GROUP_CURATOR,
                                   edit = user.role >= UserRolesEnum.GROUP_CURATOR)   

