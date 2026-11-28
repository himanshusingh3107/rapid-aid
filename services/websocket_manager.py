import logging
from typing import Any

from fastapi import WebSocket

logger = logging.getLogger(__name__)


class WebSocketConnectionManager:
    def __init__(self) -> None:
        self._active_connections: list[WebSocket] = []

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self._active_connections.append(websocket)
        logger.info("WebSocket client connected. active_clients=%d", len(self._active_connections))

    def disconnect(self, websocket: WebSocket) -> None:
        if websocket in self._active_connections:
            self._active_connections.remove(websocket)
            logger.info("WebSocket client disconnected. active_clients=%d", len(self._active_connections))

    async def broadcast(self, event_type: str, payload: dict[str, Any]) -> None:
        if not self._active_connections:
            return

        message = {"event": event_type, "payload": payload}
        stale_connections: list[WebSocket] = []

        for connection in list(self._active_connections):
            try:
                await connection.send_json(message)
            except Exception:
                stale_connections.append(connection)

        for stale in stale_connections:
            self.disconnect(stale)


ws_manager = WebSocketConnectionManager()
