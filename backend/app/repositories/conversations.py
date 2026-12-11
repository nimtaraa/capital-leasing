from time import monotonic

from app.core.errors import SessionLimitError
from app.models.call import Message


class MemoryConversations:
    def __init__(self, turns: int = 10, ttl: int = 1800, max_sessions: int = 100):
        self.turns, self.ttl, self.max_sessions = turns, ttl, max_sessions
        self._data: dict[str, tuple[float, list[Message]]] = {}

    def history(self, call_id: str) -> list[Message]:
        now = monotonic()
        for key, (updated, _) in list(self._data.items()):
            if now - updated >= self.ttl:
                del self._data[key]
        if call_id not in self._data:
            if len(self._data) >= self.max_sessions:
                raise SessionLimitError()
            self._data[call_id] = (now, [])
        _, messages = self._data[call_id]
        self._data[call_id] = (now, messages)
        return list(messages)

    def append(self, call_id: str, text: str, reply: str) -> None:
        messages = self.history(call_id)
        messages.extend([Message('user', text), Message('assistant', reply)])
        self._data[call_id] = (monotonic(), messages[-self.turns * 2:])

    def clear(self, call_id: str) -> None:
        self._data.pop(call_id, None)
