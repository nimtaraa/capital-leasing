import asyncio
from pathlib import Path

from app.core.errors import ProviderError


async def convert_to_phone(source: Path, destination: Path, ffmpeg: str) -> None:
    try:
        process = await asyncio.create_subprocess_exec(
            ffmpeg, '-nostdin', '-y', '-loglevel', 'error', '-i', str(source),
            '-ac', '1', '-ar', '8000', '-c:a', 'pcm_s16le', str(destination),
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError:
        raise ProviderError('ffmpeg could not be started') from None
    try:
        async with asyncio.timeout(15):
            await process.wait()
    except BaseException:
        if process.returncode is None:
            process.kill()
            await process.wait()
        raise
    if process.returncode != 0:
        raise ProviderError('Audio conversion failed')
