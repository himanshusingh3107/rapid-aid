from fastapi import APIRouter, status

from database import get_db_connection
from repositories import ambulance_repository, emergency_repository, hospital_repository
from schemas import (
    AmbulanceStatus,
    EmergencyRequestResponse,
    RequestStatus,
    RequestStatusUpdate,
    RouteResponse,
    SimulationStartResponse,
    SosCreateRequest,
    VitalsPayload,
)
from services.matching_service import dispatch_sos_request, upgrade_request_to_als
from services.routing_service import fetch_road_route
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


@router.post("/requests/{request_id}/upgrade-als", response_model=EmergencyRequestResponse)
async def upgrade_to_als(request_id: int) -> EmergencyRequestResponse:
    await simulation_manager.cancel_request(request_id)
    with get_db_connection() as connection:
        updated_req, freed_bls, assigned_als, updated_hospitals = upgrade_request_to_als(
            connection, request_id
        )

    for hosp in updated_hospitals:
        await ws_manager.broadcast("hospital_updated", hosp.model_dump())
    await ws_manager.broadcast("ambulance_moved", freed_bls.model_dump())
    await ws_manager.broadcast("ambulance_moved", assigned_als.model_dump())
    await ws_manager.broadcast("status_updated", updated_req.model_dump())
    return updated_req


@router.get("/requests/{request_id}/route", response_model=RouteResponse)
async def get_request_route(request_id: int) -> RouteResponse:
    with get_db_connection() as connection:
        req = emergency_repository.get_emergency_request_by_id(connection, request_id)
        waypoints: list[tuple[float, float]] = []

        if req.ambulance_id is not None and req.status != RequestStatus.ADMITTED:
            amb = ambulance_repository.get_ambulance_by_id(connection, req.ambulance_id)
            waypoints.append((amb.lat, amb.lng))

        if req.status in (RequestStatus.REQUESTED, RequestStatus.AMBULANCE_DISPATCHED):
            waypoints.append((req.pickup_lat, req.pickup_lng))

        if req.hospital_id is not None and req.status != RequestStatus.ADMITTED:
            hosp = hospital_repository.get_hospital_by_id(connection, req.hospital_id)
            waypoints.append((hosp.lat, hosp.lng))

    route = await fetch_road_route(waypoints)
    return RouteResponse(
        request_id=request_id,
        coordinates=[[lat, lng] for lat, lng in route.coordinates],
        distance_km=route.distance_km,
        duration_minutes=route.duration_minutes,
        is_road_route=route.is_road_route,
    )
