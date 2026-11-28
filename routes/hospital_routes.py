from fastapi import APIRouter

from database import get_db_connection, replace_grid_with_hospitals
from repositories import ambulance_repository, emergency_repository, hospital_repository
from schemas import (
    HospitalBedUpdateRequest,
    HospitalDiscoverRequest,
    HospitalDiscoverResponse,
    HospitalResponse,
    PlatformStateResponse,
)
from services.hospital_lookup_service import discover_hospitals_in_bounds
from services.websocket_manager import ws_manager

router = APIRouter(prefix="/api/hospitals", tags=["Hospitals"])


@router.get("", response_model=list[HospitalResponse])
async def list_hospitals() -> list[HospitalResponse]:
    with get_db_connection() as connection:
        return hospital_repository.list_hospitals(connection)


@router.post("/discover", response_model=HospitalDiscoverResponse)
async def discover_nearby_hospitals(payload: HospitalDiscoverRequest) -> HospitalDiscoverResponse:
    with get_db_connection() as connection:
        active_count = connection.execute(
            "SELECT COUNT(*) FROM emergency_requests WHERE status != 'ADMITTED'"
        ).fetchone()[0]
        if active_count > 0:
            current_state = PlatformStateResponse(
                hospitals=hospital_repository.list_hospitals(connection),
                ambulances=ambulance_repository.list_ambulances(connection),
                requests=emergency_repository.list_emergency_requests(connection),
            )
            return HospitalDiscoverResponse(
                updated=False,
                reason="Active dispatch in progress.",
                state=current_state,
            )

    hospitals = await discover_hospitals_in_bounds(
        south=payload.south,
        west=payload.west,
        north=payload.north,
        east=payload.east,
        center_lat=payload.center_lat,
        center_lng=payload.center_lng,
    )

    with get_db_connection() as connection:
        replace_grid_with_hospitals(
            connection,
            hospitals=hospitals,
            center_lat=payload.center_lat,
            center_lng=payload.center_lng,
        )
        fresh_state = PlatformStateResponse(
            hospitals=hospital_repository.list_hospitals(connection),
            ambulances=ambulance_repository.list_ambulances(connection),
            requests=emergency_repository.list_emergency_requests(connection),
        )

    await ws_manager.broadcast("state_sync", fresh_state.model_dump())
    return HospitalDiscoverResponse(updated=True, state=fresh_state)


@router.patch("/{hospital_id}/beds", response_model=HospitalResponse)
async def update_hospital_beds(
    hospital_id: int,
    payload: HospitalBedUpdateRequest,
) -> HospitalResponse:
    with get_db_connection() as connection:
        updated_hospital = hospital_repository.adjust_hospital_resources(
            connection, hospital_id, payload
        )

    await ws_manager.broadcast("hospital_updated", updated_hospital.model_dump())
    return updated_hospital
