from time import perf_counter
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from app.api.access import admin, callback
from app.knowledge.service import LIVE, Knowledge, Review
from app.schemas.calls import TextTurnRequest
from app.tools.registry import Search

router = APIRouter()
secure = APIRouter(dependencies=[Depends(admin)])
kb = APIRouter(prefix='/admin/knowledge')
Offset = Annotated[int, Query(ge=0)]


def knowledge(request: Request):
    k = request.app.state.knowledge
    if not k.db:
        raise HTTPException(503, 'Configure DATABASE_URL first')
    return k


K = Annotated[Knowledge, Depends(knowledge)]


def one(rows):
    if not rows:
        raise HTTPException(404, 'No matching record')
    return rows[0]


@router.get('/health/live')
async def live():
    return {'status': 'ok'}


@router.get('/health/ready')
async def ready(request: Request):
    state = request.app.state
    k = state.knowledge
    try:
        if k.s.knowledge_enabled or k.s.human_transfer_enabled:
            await k.db.rows('SELECT id FROM transfer_requests LIMIT 0')
        if k.s.knowledge_enabled:
            if (
                not k.s.gemini_api_key
                or not k.s.gemini_model
                or not await k.db.rows(
                    f'SELECT c.id FROM knowledge_chunks c JOIN knowledge_documents d ON d.id=c.document_id WHERE {LIVE} AND c.embedding_model=:m LIMIT 1',
                    m=k.s.embedding_model,
                )
            ):
                raise ValueError()
        if k.s.human_transfer_enabled:
            from app.agent.orchestrator import extension

            if (
                not k.s.internal_api_key
                or not k.s.office_open
                or not any(
                    extension(k.s, x) for x in ('general', 'leasing', 'auto_loan', 'fixed_deposit')
                )
            ):
                raise ValueError()
    except Exception:
        raise HTTPException(503, 'Agent dependencies unavailable') from None
    return {'status': 'ready'}


@router.get('/branches')
async def branches(k: K, offset: Offset = 0):
    return await k.branches(offset=offset)


@router.get('/branches/{id}')
async def branch(id: int, k: K):
    return one(await k.branches(id=id))


@secure.post('/agent/chat')
async def chat(payload: TextTurnRequest, request: Request):
    start = perf_counter()
    d = await request.app.state.services.calls.process_text(payload.session, payload.text)
    data = d.details or {}
    out = dict(
        session_id=payload.session,
        transcript=payload.text,
        reply=d.reply,
        intent=d.flow,
        flow=d.flow,
        source=d.source,
        selected_product=data.get('state', {}).get('product'),
        actions=data.get('actions', []),
        knowledge_used=bool(data.get('sources')),
    )
    if request.app.state.settings.debug_agent_responses:
        out.update(
            sources=data.get('sources', []),
            tool_calls=data.get('tool_calls', []),
            usage=data.get('usage', {}),
            timings=dict(data.get('timings', {}), total_ms=round((perf_counter() - start) * 1000)),
        )
    return out


@secure.get('/agent/sessions/{session_id}')
async def session(session_id: str, request: Request):
    calls = request.app.state.services.calls
    from time import monotonic

    state = calls.agent.states.get('manual:' + session_id, {}) if calls.agent else {}
    return state if state and monotonic() - state['last'] < calls.settings.session_ttl_seconds else {}


@secure.delete('/agent/sessions/{session_id}', status_code=204)
async def clear(session_id: str, request: Request):
    await request.app.state.services.calls.end_call('manual:' + session_id)


@kb.get('/sources')
async def sources(k: K, offset: Offset = 0):
    return await k.db.rows(
        'SELECT * FROM knowledge_sources ORDER BY id DESC LIMIT 50 OFFSET :o', o=offset
    )


@kb.get('/documents')
async def documents(k: K, offset: Offset = 0):
    return await k.db.rows(
        """SELECT id,source_id,title,version,category,approval_status,effective_until
        FROM knowledge_documents ORDER BY id DESC LIMIT 50 OFFSET :o""",
        o=offset,
    )


@kb.get('/documents/{id}')
async def document(id: int, k: K):
    return one(
        await k.db.rows(
            """SELECT d.*,s.source_url FROM knowledge_documents d
          JOIN knowledge_sources s ON d.source_id=s.id WHERE d.id=:id""",
            id=id,
        )
    )


@kb.post('/documents/{id}/approve')
async def approve(id: int, review: Review, k: K):
    try:
        return {'chunks': await k.index(id, review)}
    except ValueError as exc:
        raise HTTPException(
            422, 'Review rejected. Check document status, text, conflicts and expiry.'
        ) from exc


@kb.post('/documents/{id}/reject')
async def reject(id: int, k: K):
    return one(
        await k.db.rows(
            """UPDATE knowledge_documents SET approval_status='rejected',updated_at=now()
        WHERE id=:id AND approval_status='pending_review' RETURNING id""",
            id=id,
        )
    )


@kb.post('/documents/{id}/archive')
async def archive(id: int, k: K):
    return one(
        await k.db.rows(
            """UPDATE knowledge_documents SET approval_status='archived',updated_at=now()
        WHERE id=:id RETURNING id""",
            id=id,
        )
    )


@kb.post('/search')
async def search(payload: Search, k: K):
    if not k.s.knowledge_enabled:
        raise HTTPException(503, 'Knowledge is disabled')
    return await k.search(payload.query, payload.category)


@kb.post('/ingest', status_code=202)
@kb.post('/refresh', status_code=202)
@kb.post('/reindex', status_code=202)
async def enqueue(request: Request, k: K, tasks: BackgroundTasks):
    if k.lock.locked():
        raise HTTPException(409, 'Job running')
    tasks.add_task(k.job, request.url.path.endswith('/reindex'))
    return {'status': 'queued'}


@kb.get('/jobs')
async def jobs(k: K, offset: Offset = 0):
    return await k.db.rows('SELECT * FROM ingestion_jobs ORDER BY id DESC LIMIT 50 OFFSET :o', o=offset)


@kb.get('/jobs/{id}')
async def job(id: int, k: K):
    return one(await k.db.rows('SELECT * FROM ingestion_jobs WHERE id=:id', id=id))


@kb.get('/stats')
async def stats(k: K):
    return await k.db.rows(
        """SELECT approval_status,count(*) AS documents FROM knowledge_documents GROUP BY approval_status"""
    )


@secure.get('/admin/transfers')
async def transfers(k: K, offset: Offset = 0):
    return await k.db.rows(
        'SELECT * FROM transfer_requests ORDER BY requested_at DESC LIMIT 50 OFFSET :o', o=offset
    )


@secure.get('/admin/transfers/{id}')
async def transfer(id: UUID, k: K):
    return one(await k.db.rows('SELECT * FROM transfer_requests WHERE id=:id', id=id))


class Status(BaseModel):
    status: Literal['completed', 'failed', 'busy', 'timeout', 'disconnected', 'unavailable']


@router.post('/internal/transfers/{id}/status', dependencies=[Depends(callback)])
async def status(id: UUID, payload: Status, k: K):
    return one(
        await k.db.rows(
            """UPDATE transfer_requests SET status=:s,completed_at=coalesce(completed_at,now())
    WHERE id=:id AND (status IN ('requested','bridging') OR status=:s) RETURNING id,status""",
            id=id,
            s=payload.status,
        )
    )


class Claim(BaseModel):
    call_id: str


@router.post('/internal/transfers/{id}/claim', dependencies=[Depends(callback)])
async def claim(id: UUID, payload: Claim, k: K, request: Request):
    from app.agent.orchestrator import extension

    if (
        not k.s.human_transfer_enabled
        or request.app.state.services.office.status()['is_open'] is not True
    ):
        raise HTTPException(409, 'Unavailable')
    async with k.db.transaction() as q:
        t = one(
            await q.rows(
                """UPDATE transfer_requests SET status='bridging'
          WHERE id=:id AND call_id=:call AND status='requested' AND requested_at>now()-interval '2 minutes'
          RETURNING department""",
                id=id,
                call=payload.call_id,
            )
        )
        dest = extension(k.s, t['department'])
        if not dest:
            raise HTTPException(409, 'Destination unavailable')
        return {'extension': dest}


@kb.post('/documents/{id}/revise')
async def revise(id: int, k: K):
    async with k.db.transaction() as q:
        d = one(await q.rows('SELECT source_id FROM knowledge_documents WHERE id=:id', id=id))
        await q.rows('SELECT id FROM knowledge_sources WHERE id=:s FOR UPDATE', s=d['source_id'])
        return one(
            await q.rows(
                """INSERT INTO knowledge_documents(source_id,title,category,clean_content,version)
          SELECT source_id,title,category,clean_content,(SELECT max(version)+1 FROM knowledge_documents WHERE source_id=:s)
          FROM knowledge_documents WHERE id=:id RETURNING id""",
                s=d['source_id'],
                id=id,
            )
        )


secure.include_router(kb)
router.include_router(secure)
