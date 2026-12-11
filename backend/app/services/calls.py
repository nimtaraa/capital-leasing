import asyncio
from contextlib import asynccontextmanager
import json
import logging
from pathlib import Path
import re
from time import perf_counter
import wave

from app.audio.cache import AudioCache
from app.core.config import Settings
from app.core.errors import InvalidRecording, SessionLimitError
from app.interfaces.brain import BrainProvider
from app.interfaces.speech import SpeechProvider
from app.interfaces.storage import ConversationStore
from app.models.call import TurnResult, TurnStatus
from app.prompts.fixed import FALLBACK
from app.services.office import OfficeService

logger = logging.getLogger(__name__)


def valid_reply(text: str) -> bool:
    # Sinhala script, whitespace and spoken-sentence punctuation only.
    return (0 < len(text) <= 500 and any('\u0d80' <= char <= '\u0dff' for char in text)
            and all('\u0d80' <= char <= '\u0dff' or char.isspace()
                    or char in '.,?!\u200c\u200d' for char in text)
            and len([part for part in re.split(r'[.!?]+', text) if part.strip()]) <= 2)


class CallService:
    def __init__(self, settings: Settings, speech: SpeechProvider, brain: BrainProvider,
                 history: ConversationStore, audio: AudioCache, office: OfficeService):
        self.settings, self.speech, self.brain = settings, speech, brain
        self.history, self.audio, self.office = history, audio, office
        self._locks: dict[str, tuple[asyncio.Lock, int]] = {}

    @asynccontextmanager
    async def _call_lock(self, call_id: str):
        if call_id not in self._locks and len(self._locks) >= self.settings.max_sessions:
            raise SessionLimitError()
        lock, users = self._locks.get(call_id, (asyncio.Lock(), 0))
        self._locks[call_id] = (lock, users + 1)
        try:
            async with lock:
                yield
        finally:
            _, users = self._locks[call_id]
            if users == 1:
                del self._locks[call_id]
            else:
                self._locks[call_id] = (lock, users - 1)

    def _recording(self, filename: str) -> Path:
        path = Path(filename).resolve()
        root = self.settings.recording_dir.resolve()
        if not path.is_relative_to(root) or path.suffix.lower() != '.wav':
            raise InvalidRecording('Recording must be a WAV inside RECORDING_DIR')
        try:
            if not path.is_file() or path.stat().st_size > self.settings.max_recording_bytes:
                raise InvalidRecording('Recording is missing or too large')
            with wave.open(str(path), 'rb') as audio:
                if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) != (1, 2, 8000):
                    raise InvalidRecording('Recording must be 8 kHz mono PCM16 WAV')
        except (OSError, wave.Error, EOFError):
            raise InvalidRecording('Recording cannot be read as WAV') from None
        return path

    async def process_turn(self, call_id: str, filename: str) -> TurnResult:
        path = self._recording(filename)
        if path.stat().st_size < 8000:
            return TurnResult(TurnStatus.EMPTY)
        started = perf_counter()
        timings = {}
        try:
            async with asyncio.timeout(self.settings.turn_timeout_seconds):
                async with self._call_lock(call_id):
                    messages = self.history.history(call_id)
                    stage = perf_counter()
                    text = await self.speech.listen(path)
                    timings['stt_ms'] = round((perf_counter() - stage) * 1000)
                    if len(text.strip()) < 3:
                        return TurnResult(TurnStatus.EMPTY)
                    stage = perf_counter()
                    reply = await self.brain.think(messages, text, json.dumps(self.office.status()))
                    timings['brain_ms'] = round((perf_counter() - stage) * 1000)
                    if not valid_reply(reply):
                        reply = FALLBACK
                    stage = perf_counter()
                    audio_path = await self.audio.render(reply)
                    timings['tts_ms'] = round((perf_counter() - stage) * 1000)
                    self.history.append(call_id, text, reply)
                    return TurnResult(TurnStatus.OK, audio_path)
        except Exception as error:
            # Do not log exception contents: third-party errors can contain caller data.
            logger.warning('call_id=%s failure=%s', call_id, type(error).__name__)
            fallback = self.audio.path_for(FALLBACK)
            return TurnResult(TurnStatus.ERROR, fallback if fallback.is_file() else None)
        finally:
            logger.info('call_id=%s total_ms=%d stages=%s', call_id,
                        (perf_counter() - started) * 1000, timings)

    async def end_call(self, call_id: str) -> None:
        async with self._call_lock(call_id):
            self.history.clear(call_id)
