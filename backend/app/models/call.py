from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Literal


class TurnStatus(StrEnum):
    OK = 'ok'
    EMPTY = 'empty'
    ERROR = 'error'


@dataclass(frozen=True)
class Message:
    role: Literal['user', 'assistant']
    text: str


@dataclass(frozen=True)
class TurnResult:
    status: TurnStatus
    audio_path: Path | None = None
    actions: tuple = ()
