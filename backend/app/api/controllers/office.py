from typing import Annotated

from fastapi import APIRouter, Depends

from app.dependencies import Services, get_services

router = APIRouter(tags=['office'])


@router.get('/office-status')
@router.get('/office/status')
def office_status(services: Annotated[Services, Depends(get_services)]):
    return services.office.status()
