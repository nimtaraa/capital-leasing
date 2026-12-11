from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Path
from fastapi.responses import PlainTextResponse

from app.core.errors import InvalidRecording, SessionLimitError
from app.dependencies import Services, get_services
from app.schemas.calls import CallTurnRequest, CallTurnResponse

router = APIRouter(tags=['calls'])
ServiceDependency = Annotated[Services, Depends(get_services)]


async def run_turn(payload: CallTurnRequest, services: Services):
    try:
        return await services.calls.process_turn(payload.uuid, payload.file)
    except InvalidRecording as error:
        raise HTTPException(status_code=400, detail=str(error)) from None


@router.post('/turn', response_class=PlainTextResponse)
async def legacy_turn(payload: Annotated[CallTurnRequest, Form()], services: ServiceDependency):
    result = await run_turn(payload, services)
    # Preserve the existing Lua path-or-EMPTY contract, including on provider failures.
    return str(result.audio_path) if result.audio_path else 'EMPTY'


@router.post('/calls/turn', response_model=CallTurnResponse)
async def turn(payload: CallTurnRequest, services: ServiceDependency):
    result = await run_turn(payload, services)
    return CallTurnResponse(status=result.status,
                            audio_path=str(result.audio_path) if result.audio_path else None)


@router.delete('/calls/{call_id}', status_code=204)
async def end_call(call_id: Annotated[str, Path(min_length=1, max_length=64, pattern=r'^[A-Za-z0-9_-]+$')],
                   services: ServiceDependency):
    try:
        await services.calls.end_call(call_id)
    except SessionLimitError:
        raise HTTPException(status_code=503, detail='Call capacity reached') from None
