from pathlib import Path
from typing import Protocol


class SpeechProvider(Protocol):
    async def listen(self, wav_path: Path) -> str: ...
    async def speak(self, text: str) -> bytes: ...
