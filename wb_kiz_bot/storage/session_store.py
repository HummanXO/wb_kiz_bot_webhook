from typing import Dict


class InMemorySessionStore:
    def __init__(self) -> None:
        self._store: Dict[int, Dict] = {}

    def get(self, chat_id: int) -> Dict:
        if chat_id not in self._store:
            self._store[chat_id] = {}
        return self._store[chat_id]

    def set(self, chat_id: int, data: Dict) -> None:
        self._store[chat_id] = dict(data)

    def clear(self, chat_id: int) -> None:
        self._store.pop(chat_id, None)
