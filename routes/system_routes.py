from typing import Optional

from fastapi import APIRouter, Body

from database import get_db_connection, reset_database
from repositories import ambulance_repository, emergency_repository, hospital_repository
from schemas import (
    AmbulanceResponse,
    PlatformStateResponse,
    ResetLocationRequest,
    ResetResponse,
)
from services.simulation_service import simulation_manager
from services.websocket_manager import ws_manager

router = APIRouter(prefix="/api", tags=["System"])


def _fetch_platform_state() -> PlatformStateResponse:
    with get_db_connection() as connection:
        return PlatformStateResponse(
            hospitals=hospital_repository.list_hospitals(connection),
            ambulances=ambulance_repository.list_ambulances(connection),
            requests=emergency_repository.list_emergency_requests(connection),
        )


@router.get("/health")
async def health_check() -> dict[str, str]:
    with get_db_connection() as connection:
        connection.execute("SELECT 1").fetchone()
    return {"status": "healthy"}


@router.get("/state", response_model=PlatformStateResponse)
async def get_platform_state() -> PlatformStateResponse:
    return _fetch_platform_state()


@router.get("/ambulances", response_model=list[AmbulanceResponse])
async def list_ambulances() -> list[AmbulanceResponse]:
    with get_db_connection() as connection:
        return ambulance_repository.list_ambulances(connection)


@router.post("/reset", response_model=ResetResponse)
async def reset_demo_state(
    payload: Optional[ResetLocationRequest] = Body(default=None),
) -> ResetResponse:
    await simulation_manager.cancel_all()
    if payload is not None:
        reset_database(center_lat=payload.center_lat, center_lng=payload.center_lng)
        message = (
            f"Platform grid centered at ({payload.center_lat:.4f}, {payload.center_lng:.4f})."
        )
    else:
        reset_database()
        message = "Platform reset to initial seed state."
    fresh_state = _fetch_platform_state()
    await ws_manager.broadcast("demo_reset", fresh_state.model_dump())
    return ResetResponse(
        message=message,
        state=fresh_state,
    )
