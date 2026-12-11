import asyncio
from collections import deque
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from time import monotonic

import httpx

from app.core.config import Settings
from app.core.errors import ProviderError


def retry_delay(value: str | None) -> float:
    if not value:
        return 1.0
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            return max(0.0, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return 1.0


class SinhalaSpeechProvider:
    def __init__(self, settings: Settings, client: httpx.AsyncClient):
        self.settings, self.client = settings, client
        self._slots = asyncio.Semaphore(2)
        self._rate_lock = asyncio.Lock()
        self._requests: deque[float] = deque()

    async def _rate_limit(self) -> None:
        # One process/key: includes retries, STT, and TTS in the same budget.
        async with self._rate_lock:
            while True:
                now = monotonic()
                while self._requests and now - self._requests[0] >= 60:
                    self._requests.popleft()
                if len(self._requests) < 20:
                    self._requests.append(now)
                    return
                await asyncio.sleep(max(0.01, 60 - (now - self._requests[0])))

    async def _request(self, endpoint: str, **kwargs) -> httpx.Response:
        if not self.settings.sinhala_api_key:
            raise ProviderError('Speech provider is not configured')
        async with self._slots:
            for attempt in range(3):
                await self._rate_limit()
                try:
                    response = await self.client.post(
                        self.settings.sinhala_base_url.rstrip('/') + endpoint,
                        headers={'Authorization': f'Bearer {self.settings.sinhala_api_key}'},
                        **kwargs,
                    )
                except httpx.HTTPError:
                    raise ProviderError('Speech request failed') from None
                if response.status_code in (429, 503) and attempt < 2:
                    delay = retry_delay(response.headers.get('Retry-After'))
                    # Do not retry earlier than requested; fall back if the wait is excessive.
                    if delay > self.settings.turn_timeout_seconds:
                        raise ProviderError('Speech retry exceeds call budget')
                    await asyncio.sleep(delay)
                    continue
                if response.is_error:
                    raise ProviderError('Speech API returned an error')
                return response
        raise ProviderError('Speech retries exhausted')

    async def listen(self, wav_path: Path) -> str:
        audio = await asyncio.to_thread(wav_path.read_bytes)
        response = await self._request('/audio/transcriptions',
            data={'model': 'sinhala-asr-1'}, files={'file': ('recording.wav', audio, 'audio/wav')})
        try:
            text = response.json()['text']
            if not isinstance(text, str):
                raise ValueError()
            return text.strip()
        except (ValueError, KeyError, TypeError):
            raise ProviderError('Invalid transcription response') from None

    async def speak(self, text: str) -> bytes:
        if not text.strip() or len(text) > 1000:
            raise ProviderError('Speech text is empty or too long')
        response = await self._request('/audio/speech', json={
            'model': 'sinhala-tts-1', 'voice': 'default', 'input': text, 'response_format': 'wav',
        })
        audio = response.content
        if audio[:4] != b'RIFF' or audio[8:12] != b'WAVE':
            raise ProviderError('Speech API did not return WAV audio')
        return audio
