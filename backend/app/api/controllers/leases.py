from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path

from app.dependencies import Services, get_services
from app.schemas.leases import DemoLeaseResponse

router = APIRouter(tags=['demo leases'])


@router.get('/leases/demo/{reference}', response_model=DemoLeaseResponse)
def demo_lease(reference: Annotated[str, Path(max_length=64)],
               services: Annotated[Services, Depends(get_services)]):
    if services.leases is None:
        raise HTTPException(status_code=404, detail='Demo leases are disabled')
    lease = services.leases.get_demo(reference)
    if lease is None:
        raise HTTPException(status_code=404, detail='Demo lease not found')
    return asdict(lease)
