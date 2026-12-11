from collections.abc import Sequence
from typing import Protocol

from app.models.call import Message


class BrainProvider(Protocol):
    async def think(self, history: Sequence[Message], text: str, context: str) -> str: ...
