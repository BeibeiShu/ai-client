import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from uuid import UUID


class SyncBroadcaster:
    def __init__(self) -> None:
        self._clients: dict[asyncio.Queue[str], UUID] = {}

    def publish(self, event_type: str, conversation_id: UUID, user_id: UUID) -> None:
        self._publish(
            {"type": event_type, "conversation_id": str(conversation_id)},
            user_id=user_id,
        )

    def publish_theme(self, user_id: UUID, theme: str) -> None:
        self._publish({"type": "theme_changed", "theme": theme}, user_id=user_id)

    def publish_project(self, user_id: UUID) -> None:
        self._publish({"type": "project_changed"}, user_id=user_id)

    def _publish(self, payload: dict[str, str], *, user_id: UUID | None = None) -> None:
        event = json.dumps({**payload, "timestamp": datetime.now(UTC).isoformat()})
        for queue, subscriber_id in self._clients.items():
            if user_id is not None and subscriber_id != user_id:
                continue
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(event)

    async def stream(self, user_id: UUID) -> AsyncIterator[str]:
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=128)
        self._clients[queue] = user_id
        try:
            yield ": connected\n\n"
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    yield ": ping\n\n"
                else:
                    yield f"data: {event}\n\n"
        finally:
            del self._clients[queue]
