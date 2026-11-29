import asyncio
import logging

from config import get_settings
from database import get_db_connection
from exceptions import InvalidStateTransitionError, SimulationConflictError
from repositories import ambulance_repository, emergency_repository, hospital_repository
from schemas import AmbulanceStatus, RequestStatus
from services.matching_service import calculate_haversine_km, estimate_eta_minutes
from services.routing_service import fetch_road_route, resample_route_points
from services.websocket_manager import ws_manager

logger = logging.getLogger(__name__)
ARRIVING_SOON_THRESHOLD_KM = 0.5


class SimulationManager:
    def __init__(self) -> None:
        self._active_tasks: dict[int, asyncio.Task[None]] = {}
        self.arriving_alert_requests: set[int] = set()

    def start_simulation(self, request_id: int) -> None:
        existing_task = self._active_tasks.get(request_id)
        if existing_task is not None and not existing_task.done():
            raise SimulationConflictError(
                f"GPS simulation is already running for request {request_id}."
            )

        with get_db_connection() as connection:
            emergency_request = emergency_repository.get_emergency_request_by_id(
                connection, request_id
            )
            if emergency_request.status == RequestStatus.ADMITTED:
                raise InvalidStateTransitionError(
                    f"Request {request_id} is already ADMITTED."
                )
            if emergency_request.ambulance_id is None or emergency_request.hospital_id is None:
                raise InvalidStateTransitionError(
                    f"Request {request_id} does not have an assigned ambulance and hospital."
                )

        task = asyncio.create_task(
            self._run_simulation_loop(request_id),
            name=f"gps-sim-request-{request_id}",
        )
        self._active_tasks[request_id] = task
        task.add_done_callback(lambda _finished: self._active_tasks.pop(request_id, None))

    async def cancel_request(self, request_id: int) -> None:
        task = self._active_tasks.get(request_id)
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._active_tasks.pop(request_id, None)
        self.arriving_alert_requests.discard(request_id)

    async def cancel_all(self) -> None:
        tasks = list(self._active_tasks.values())
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._active_tasks.clear()
        self.arriving_alert_requests.clear()

    async def _run_simulation_loop(self, request_id: int) -> None:
        settings = get_settings()
        steps = max(2, settings.simulation_steps_per_leg)
        interval = settings.simulation_interval_seconds

        try:
            with get_db_connection() as connection:
                request_record = emergency_repository.get_emergency_request_by_id(
                    connection, request_id
                )
                if request_record.ambulance_id is None or request_record.hospital_id is None:
                    return
                ambulance = ambulance_repository.get_ambulance_by_id(
                    connection, request_record.ambulance_id
                )
                hospital = hospital_repository.get_hospital_by_id(
                    connection, request_record.hospital_id
                )

            # Leg 1: Ambulance current position -> Patient pickup
            if request_record.status in (
                RequestStatus.REQUESTED,
                RequestStatus.AMBULANCE_DISPATCHED,
            ):
                await self._interpolate_leg(
                    request_id=request_id,
                    ambulance_id=ambulance.id,
                    start_lat=ambulance.lat,
                    start_lng=ambulance.lng,
                    end_lat=request_record.pickup_lat,
                    end_lng=request_record.pickup_lng,
                    target_status=RequestStatus.AMBULANCE_DISPATCHED,
                    ambulance_status=AmbulanceStatus.DISPATCHED,
                    steps=steps,
                    interval=interval,
                )

                with get_db_connection() as connection:
                    picked_up_req = emergency_repository.update_request_status(
                        connection, request_id, RequestStatus.PATIENT_PICKED_UP
                    )
                await ws_manager.broadcast("status_updated", picked_up_req.model_dump())
                await asyncio.sleep(interval)

            # Leg 2: Patient pickup -> Locked Hospital
            with get_db_connection() as connection:
                latest_ambulance = ambulance_repository.get_ambulance_by_id(
                    connection, ambulance.id
                )
                en_route_req = emergency_repository.update_request_status(
                    connection, request_id, RequestStatus.EN_ROUTE_HOSPITAL
                )
                en_route_amb = ambulance_repository.update_ambulance_position_and_status(
                    connection,
                    ambulance_id=ambulance.id,
                    lat=latest_ambulance.lat,
                    lng=latest_ambulance.lng,
                    status=AmbulanceStatus.EN_ROUTE_HOSPITAL,
                )

            await ws_manager.broadcast("status_updated", en_route_req.model_dump())
            await ws_manager.broadcast("ambulance_moved", en_route_amb.model_dump())

            await self._interpolate_leg(
                request_id=request_id,
                ambulance_id=ambulance.id,
                start_lat=en_route_amb.lat,
                start_lng=en_route_amb.lng,
                end_lat=hospital.lat,
                end_lng=hospital.lng,
                target_status=RequestStatus.EN_ROUTE_HOSPITAL,
                ambulance_status=AmbulanceStatus.EN_ROUTE_HOSPITAL,
                steps=steps,
                interval=interval,
                hospital_name=hospital.name,
            )

            self.arriving_alert_requests.discard(request_id)
            with get_db_connection() as connection:
                admitted_req = emergency_repository.update_request_status(
                    connection, request_id, RequestStatus.ADMITTED, eta_minutes=0.0
                )
                freed_amb = ambulance_repository.update_ambulance_position_and_status(
                    connection,
                    ambulance_id=ambulance.id,
                    lat=hospital.lat,
                    lng=hospital.lng,
                    status=AmbulanceStatus.AVAILABLE,
                    clear_request=True,
                )

            await ws_manager.broadcast("status_updated", admitted_req.model_dump())
            await ws_manager.broadcast("ambulance_moved", freed_amb.model_dump())
            logger.info("Completed GPS simulation for request_id=%d", request_id)
        except asyncio.CancelledError:
            logger.info("Cancelled GPS simulation for request_id=%d", request_id)
            raise
        except Exception:
            logger.exception("Unexpected error in GPS simulation for request_id=%d", request_id)

    async def _interpolate_leg(
        self,
        request_id: int,
        ambulance_id: int,
        start_lat: float,
        start_lng: float,
        end_lat: float,
        end_lng: float,
        target_status: RequestStatus,
        ambulance_status: AmbulanceStatus,
        steps: int,
        interval: float,
        hospital_name: str | None = None,
    ) -> None:
        route = await fetch_road_route([(start_lat, start_lng), (end_lat, end_lng)])
        points = resample_route_points(route.coordinates, steps)
        if not points:
            return

        for step_index, (current_lat, current_lng) in enumerate(points, start=1):
            remaining_km = calculate_haversine_km(current_lat, current_lng, end_lat, end_lng)
            remaining_eta = 0.0 if step_index == len(points) else estimate_eta_minutes(remaining_km)

            with get_db_connection() as connection:
                updated_amb = ambulance_repository.update_ambulance_position_and_status(
                    connection,
                    ambulance_id=ambulance_id,
                    lat=current_lat,
                    lng=current_lng,
                    status=ambulance_status,
                )
                updated_req = emergency_repository.update_request_status(
                    connection,
                    request_id=request_id,
                    next_status=target_status,
                    eta_minutes=remaining_eta,
                )

            await ws_manager.broadcast("ambulance_moved", updated_amb.model_dump())
            await ws_manager.broadcast("status_updated", updated_req.model_dump())
            if (
                target_status == RequestStatus.EN_ROUTE_HOSPITAL
                and remaining_km <= ARRIVING_SOON_THRESHOLD_KM
                and request_id not in self.arriving_alert_requests
            ):
                self.arriving_alert_requests.add(request_id)
                await ws_manager.broadcast(
                    "hospital_arriving_soon",
                    {
                        "request_id": request_id,
                        "hospital_id": updated_req.hospital_id,
                        "hospital_name": hospital_name or "Target ER",
                        "ambulance_id": updated_amb.id,
                        "vehicle_no": updated_amb.vehicle_no,
                        "distance_km": round(remaining_km, 2),
                        "eta_minutes": updated_req.eta_minutes,
                        "emergency_type": updated_req.emergency_type.value,
                        "severity": updated_req.severity.value,
                    },
                )
            await asyncio.sleep(interval)


simulation_manager = SimulationManager()
