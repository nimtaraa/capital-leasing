from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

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
            from app.agent.orchestrator import AgentOrchestrator
            from app.database import Database
            from app.knowledge.service import Knowledge

            db = Database(settings) if settings.database_url else None
            app.state.knowledge = Knowledge(settings, db, client)
            calls = app.state.services.calls
            if settings.knowledge_enabled or settings.human_transfer_enabled:
                calls.agent = AgentOrchestrator(settings, app.state.knowledge, calls.brain)
            try:
                yield
            finally:
                if db:
                    await db.engine.dispose()

    application = FastAPI(title='Capital Leasing Sinhala Voice Backend', lifespan=lifespan)
    from fastapi.responses import JSONResponse

    from app.core.errors import SessionLimitError

    @application.exception_handler(SessionLimitError)
    async def busy(request, exc):
        return JSONResponse({'detail': 'Call capacity reached'}, status_code=503)

    application.include_router(router)
    return application


app = create_app()
