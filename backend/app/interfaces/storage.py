from typing import Protocol

from app.models.call import Message
from app.models.lease import Lease


class ConversationStore(Protocol):
    def history(self, call_id: str) -> list[Message]: ...
    def append(self, call_id: str, text: str, reply: str) -> None: ...
    def clear(self, call_id: str) -> None: ...


class LeaseRepository(Protocol):
    def get(self, reference: str) -> Lease | None: ...
