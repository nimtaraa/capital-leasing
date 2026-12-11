import shutil

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter(tags=['health'])


@router.get('/health')
def health():
    return {'status': 'ok'}


@router.get('/ready')
def ready(request: Request):
    settings = request.app.state.settings
    checks = {
        'speech_configured': bool(settings.sinhala_api_key),
        'brain_configured': bool(settings.gemini_api_key and settings.gemini_model),
        'ffmpeg_available': shutil.which(settings.ffmpeg_bin) is not None,
        'recording_directory_exists': settings.recording_dir.is_dir(),
    }
    # Local configuration check, not an upstream availability or quota probe.
    return JSONResponse({'ready': all(checks.values()), 'checks': checks},
                        status_code=200 if all(checks.values()) else 503)
