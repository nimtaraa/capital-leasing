from pathlib import Path as FilePath
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Path
from fastapi.responses import FileResponse, PlainTextResponse

from app.api.access import internal
from app.core.errors import InvalidRecording, SessionLimitError
from app.dependencies import Services, get_services
from app.schemas.calls import CallTurnRequest, CallTurnResponse, TextTurnRequest
from app.services.routing import Decision

router = APIRouter(tags=['calls'])
ServiceDependency = Annotated[Services, Depends(get_services)]


@router.get('/test', include_in_schema=False)
async def test_page():
    return FileResponse(FilePath(__file__).with_name('test.html'))


@router.get('/test/knowledge.js', include_in_schema=False)
async def knowledge_script():
    return FileResponse(FilePath(__file__).with_name('knowledge.js'), media_type='text/javascript')


@router.get('/test/knowledge.css', include_in_schema=False)
async def knowledge_styles():
    return FileResponse(FilePath(__file__).with_name('knowledge.css'), media_type='text/css')


@router.post('/calls/text', response_model_exclude_none=True)
async def text_turn(payload: TextTurnRequest, services: ServiceDependency) -> Decision:
    try:
        d = await services.calls.process_text(payload.session, payload.text)
        return Decision(d.flow, d.reply, d.source)
    except SessionLimitError:
        raise HTTPException(status_code=503, detail='Call capacity reached') from None


@router.delete('/calls/text/{session}', status_code=204)
async def clear_text(
    session: Annotated[str, Path(max_length=64, pattern=r'^[A-Za-z0-9_-]+$')],
    services: ServiceDependency,
):
    await services.calls.end_call('manual:' + session)


async def run_turn(payload: CallTurnRequest, services: Services, mode='legacy'):
    try:
        return await services.calls.process_turn(payload.uuid, payload.file, mode)
    except InvalidRecording as error:
        raise HTTPException(status_code=400, detail=str(error)) from None


@router.post('/turn', response_class=PlainTextResponse)
async def legacy_turn(payload: Annotated[CallTurnRequest, Form()], services: ServiceDependency):
    result = await run_turn(payload, services)
    # Preserve the existing Lua path-or-EMPTY contract, including on provider failures.
    return str(result.audio_path) if result.audio_path else 'EMPTY'


@router.post('/calls/turn', response_model=CallTurnResponse, dependencies=[Depends(internal)])
async def turn(payload: CallTurnRequest, services: ServiceDependency):
    result = await run_turn(payload, services, 'phone')
    return CallTurnResponse(
        status=result.status,
        actions=[{k: a[k] for k in ('type', 'department', 'request_id')} for a in result.actions],
        audio_path=str(result.audio_path) if result.audio_path else None,
    )


@router.delete('/calls/{call_id}', status_code=204, dependencies=[Depends(internal)])
async def end_call(
    call_id: Annotated[str, Path(min_length=1, max_length=64, pattern=r'^[A-Za-z0-9_-]+$')],
    services: ServiceDependency,
):
    try:
        await services.calls.end_call(call_id)
    except SessionLimitError:
        raise HTTPException(status_code=503, detail='Call capacity reached') from None
