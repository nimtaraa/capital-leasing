import asyncio
import hashlib
import logging
from pathlib import Path
from tempfile import TemporaryDirectory

from app.audio.conversion import convert_to_phone
from app.interfaces.speech import SpeechProvider


class AudioCache:
    def __init__(self, directory: Path, ffmpeg: str, speech: SpeechProvider,
                 namespace: str = 'sinhala-tts-1-default-8000-v1'):
        self.directory = directory.resolve()
        self.ffmpeg, self.speech, self.namespace = ffmpeg, speech, namespace
        self._lock = asyncio.Lock()

    def path_for(self, text: str) -> Path:
        key = hashlib.sha256((self.namespace + '\0' + text).encode('utf-8')).hexdigest()
        return self.directory / f'{key}.wav'

    async def render(self, text: str) -> Path:
        path = self.path_for(text)
        async with self._lock:
            logging.info('audio_cache_hit=%s',path.is_file())
            if path.is_file():
                return path
            self.directory.mkdir(parents=True, exist_ok=True)
            audio = await self.speech.speak(text)
            with TemporaryDirectory(dir=self.directory) as temporary:
                source, output = Path(temporary) / 'source.wav', Path(temporary) / 'phone.wav'
                source.write_bytes(audio)
                await convert_to_phone(source, output, self.ffmpeg)
                output.chmod(0o644)
                output.replace(path)
        return path
