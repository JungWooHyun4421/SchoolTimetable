from __future__ import annotations

import asyncio
from typing import Any
from fastapi import WebSocket


class ConnectionManager:
    """실시간 출결 동기화를 위한 WebSocket 브로드캐스트 매니저."""

    def __init__(self) -> None:
        self._connections: set[WebSocket] = set()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self._connections.add(websocket)

    def disconnect(self, websocket: WebSocket) -> None:
        self._connections.discard(websocket)

    @property
    def active_count(self) -> int:
        return len(self._connections)

    async def broadcast(self, message: dict[str, Any]) -> None:
        targets = list(self._connections)
        if not targets:
            return

        async def _send(ws: WebSocket) -> WebSocket | None:
            try:
                await asyncio.wait_for(ws.send_json(message), timeout=2.0)
                return None
            except Exception:
                return ws

        results = await asyncio.gather(*(_send(ws) for ws in targets))
        for stale_ws in results:
            if stale_ws is not None:
                self._connections.discard(stale_ws)
