from typing import Annotated

from fastapi import APIRouter, Depends

from app.dependencies import Services, get_services

router = APIRouter(tags=['office'])


@router.get('/office-status')
@router.get('/office/status', operation_id='office_status_nested')
def office_status(services: Annotated[Services, Depends(get_services)]):
    return services.office.status()
