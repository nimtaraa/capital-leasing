from contextlib import asynccontextmanager

from fastapi import FastAPI
import httpx

from app.api.router import router
from app.core.config import Settings
from app.core.logging import configure_logging
from app.dependencies import Services, build_services


def create_app(settings: Settings | None = None, services: Services | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        configure_logging()
        async with httpx.AsyncClient(timeout=settings.request_timeout_seconds) as client:
            app.state.settings = settings
            app.state.services = services or build_services(settings, client)
            yield

    application = FastAPI(title='Capital Leasing Sinhala Voice Backend', lifespan=lifespan)
    application.include_router(router)
    return application


app = create_app()
