"""Loopback-only conversation preview without phone or administration routes."""

from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.agent.orchestrator import AgentOrchestrator
from app.api.controllers import calls
from app.dependencies import build_services

PAGE = Path(calls.__file__).with_name('test.html')


def preview_app(knowledge):
    app = FastAPI(openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost'])
    services = build_services(knowledge.s, knowledge.client)
    services.calls.agent = AgentOrchestrator(knowledge.s, knowledge, services.calls.brain)
    app.state.services = services
    app.add_api_route('/calls/text', calls.text_turn, methods=['POST'])
    app.add_api_route(
        '/calls/text/{session}', calls.clear_text, methods=['DELETE'], status_code=204
    )

    @app.get('/test', response_class=HTMLResponse)
    def page():
        template = PAGE.read_text(encoding='utf8')
        page = template.split('<!-- admin-start -->')[0] + template.split('<!-- admin-end -->')[1]
        return page.replace(
            '<main>',
            '<style>details{display:none}</style><main>'
            '<strong>Development only · Unverified website content · No live transfers</strong>',
        )

    return app


async def serve(knowledge):
    print('Unverified development chat at http://127.0.0.1:8001/test')
    config = uvicorn.Config(preview_app(knowledge), host='127.0.0.1', port=8001)
    await uvicorn.Server(config).serve()
