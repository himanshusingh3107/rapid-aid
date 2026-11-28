from fastapi import APIRouter, status

from database import get_db_connection
from repositories import ambulance_repository, emergency_repository, hospital_repository
from schemas import (
    AmbulanceStatus,
    EmergencyRequestResponse,
    RequestStatus,
    RequestStatusUpdate,
    SimulationStartResponse,
    SosCreateRequest,
    VitalsPayload,
)
from services.matching_service import dispatch_sos_request
from services.simulation_service import simulation_manager
from services.websocket_manager import ws_manager

router = APIRouter(prefix="/api", tags=["Emergency Requests"])


@router.get("/requests", response_model=list[EmergencyRequestResponse])
async def list_requests() -> list[EmergencyRequestResponse]:
    with get_db_connection() as connection:
        return emergency_repository.list_emergency_requests(connection)


@router.post(
    "/sos",
    response_model=EmergencyRequestResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_sos(payload: SosCreateRequest) -> EmergencyRequestResponse:
    with get_db_connection() as connection:
        created_request, locked_hospital, dispatched_ambulance = dispatch_sos_request(
            connection, payload
        )

    await ws_manager.broadcast("sos_created", created_request.model_dump())
    await ws_manager.broadcast("hospital_updated", locked_hospital.model_dump())
    await ws_manager.broadcast("ambulance_moved", dispatched_ambulance.model_dump())
    return created_request


@router.post("/requests/{request_id}/vitals", response_model=EmergencyRequestResponse)
async def submit_vitals(
    request_id: int,
    payload: VitalsPayload,
) -> EmergencyRequestResponse:
    with get_db_connection() as connection:
        updated_request = emergency_repository.update_request_vitals(
            connection, request_id, payload
        )

    await ws_manager.broadcast("vitals_updated", updated_request.model_dump())
    return updated_request


@router.post("/requests/{request_id}/status", response_model=EmergencyRequestResponse)
async def update_status(
    request_id: int,
    payload: RequestStatusUpdate,
) -> EmergencyRequestResponse:
    updated_ambulance = None
    with get_db_connection() as connection:
        eta_override = 0.0 if payload.status == RequestStatus.ADMITTED else None
        updated_request = emergency_repository.update_request_status(
            connection, request_id, payload.status, eta_minutes=eta_override
        )
        if updated_request.ambulance_id is not None:
            ambulance = ambulance_repository.get_ambulance_by_id(
                connection, updated_request.ambulance_id
            )
            if payload.status == RequestStatus.EN_ROUTE_HOSPITAL:
                updated_ambulance = ambulance_repository.update_ambulance_position_and_status(
                    connection,
                    ambulance_id=ambulance.id,
                    lat=ambulance.lat,
                    lng=ambulance.lng,
                    status=AmbulanceStatus.EN_ROUTE_HOSPITAL,
                )
            elif payload.status == RequestStatus.ADMITTED:
                updated_ambulance = ambulance_repository.update_ambulance_position_and_status(
                    connection,
                    ambulance_id=ambulance.id,
                    lat=ambulance.lat,
                    lng=ambulance.lng,
                    status=AmbulanceStatus.AVAILABLE,
                    clear_request=True,
                )

    await ws_manager.broadcast("status_updated", updated_request.model_dump())
    if updated_ambulance is not None:
        await ws_manager.broadcast("ambulance_moved", updated_ambulance.model_dump())
    return updated_request


@router.post("/requests/{request_id}/simulate", response_model=SimulationStartResponse)
async def simulate_gps_movement(request_id: int) -> SimulationStartResponse:
    simulation_manager.start_simulation(request_id)
    return SimulationStartResponse(
        request_id=request_id,
        message=f"Started real-time GPS simulation for emergency request #{request_id}.",
    )
