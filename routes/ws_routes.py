import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from database import get_db_connection
from repositories import ambulance_repository, emergency_repository, hospital_repository
from schemas import PlatformStateResponse
from services.websocket_manager import ws_manager

logger = logging.getLogger(__name__)
router = APIRouter(tags=["WebSockets"])


@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    await ws_manager.connect(websocket)
    try:
        with get_db_connection() as connection:
            initial_state = PlatformStateResponse(
                hospitals=hospital_repository.list_hospitals(connection),
                ambulances=ambulance_repository.list_ambulances(connection),
                requests=emergency_repository.list_emergency_requests(connection),
            )
        await websocket.send_json(
            {"event": "state_sync", "payload": initial_state.model_dump()}
        )

        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        ws_manager.disconnect(websocket)
    except Exception:
        logger.exception("WebSocket session terminated unexpectedly.")
        ws_manager.disconnect(websocket)
