from fastapi import APIRouter

from app.api.controllers import calls, health, leases, office, management

router = APIRouter()
for controller in (health, calls, office, leases, management):
    router.include_router(controller.router)
