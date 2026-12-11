"""Run explicitly before calls: python -m app.audio.warmup."""
import asyncio

import httpx

from app.audio.cache import AudioCache
from app.core.config import Settings
from app.prompts.fixed import FALLBACK, GREETING
from app.providers.speech.sinhala import SinhalaSpeechProvider


async def main():
    settings = Settings()
    async with httpx.AsyncClient(timeout=settings.request_timeout_seconds) as client:
        speech = SinhalaSpeechProvider(settings, client)
        cache = AudioCache(settings.tts_dir, settings.ffmpeg_bin, speech)
        for name, text in [('greeting', GREETING), ('fallback', FALLBACK)]:
            async with asyncio.timeout(settings.turn_timeout_seconds):
                path = await cache.render(text)
            print(f'{name}: {path}')


if __name__ == '__main__':
    asyncio.run(main())
