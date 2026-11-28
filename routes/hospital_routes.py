from fastapi import APIRouter

from database import get_db_connection
from repositories import hospital_repository
from schemas import HospitalBedUpdateRequest, HospitalResponse
from services.websocket_manager import ws_manager

router = APIRouter(prefix="/api/hospitals", tags=["Hospitals"])


@router.get("", response_model=list[HospitalResponse])
async def list_hospitals() -> list[HospitalResponse]:
    with get_db_connection() as connection:
        return hospital_repository.list_hospitals(connection)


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
