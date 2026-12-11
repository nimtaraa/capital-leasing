from fastapi import APIRouter

from app.api.controllers import calls, health, leases, office

router = APIRouter()
for controller in (health, calls, office, leases):
    router.include_router(controller.router)
