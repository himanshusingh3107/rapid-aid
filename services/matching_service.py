import logging
import math
import sqlite3

from config import get_settings
from exceptions import NoAvailableAmbulanceError, NoCapableHospitalError
from repositories import ambulance_repository, emergency_repository, hospital_repository
from schemas import (
    AmbulanceResponse,
    EmergencyRequestResponse,
    EmergencyType,
    HospitalBedUpdateRequest,
    HospitalResponse,
    SeverityLevel,
    SosCreateRequest,
)

logger = logging.getLogger(__name__)

EARTH_RADIUS_KM = 6371.0

EMERGENCY_SPECIALIST_MAP: dict[EmergencyType, str] = {
    EmergencyType.CARDIAC: "Cardiologist",
    EmergencyType.TRAUMA: "Trauma",
    EmergencyType.STROKE: "Neurologist",
    EmergencyType.GENERAL: "General",
}


def calculate_haversine_km(lat_a: float, lng_a: float, lat_b: float, lng_b: float) -> float:
    lat_a_rad = math.radians(lat_a)
    lat_b_rad = math.radians(lat_b)
    delta_lat = math.radians(lat_b - lat_a)
    delta_lng = math.radians(lng_b - lng_a)

    haversine_a = (
        math.sin(delta_lat / 2.0) ** 2
        + math.cos(lat_a_rad) * math.cos(lat_b_rad) * math.sin(delta_lng / 2.0) ** 2
    )
    central_angle = 2.0 * math.atan2(math.sqrt(haversine_a), math.sqrt(1.0 - haversine_a))
    return EARTH_RADIUS_KM * central_angle


def estimate_eta_minutes(distance_km: float, urban_speed_kmh: float | None = None) -> float:
    speed_kmh = urban_speed_kmh or get_settings().urban_speed_kmh
    if distance_km <= 0.05:
        return 0.5
    raw_minutes = (distance_km / speed_kmh) * 60.0
    return round(max(1.0, raw_minutes), 1)


def _evaluate_hospital_eligibility(
    hospital: HospitalResponse,
    required_specialist: str,
    severity: SeverityLevel,
) -> list[str]:
    reasons: list[str] = []
    if severity == SeverityLevel.CRITICAL and hospital.icu_beds <= 0:
        reasons.append("0 ICU beds")
    elif severity == SeverityLevel.MODERATE and (hospital.icu_beds + hospital.general_beds) <= 0:
        reasons.append("0 beds available")

    if required_specialist not in hospital.specialists:
        reasons.append(f"missing {required_specialist} specialist")

    return reasons


def dispatch_sos_request(
    connection: sqlite3.Connection,
    sos_payload: SosCreateRequest,
) -> tuple[EmergencyRequestResponse, HospitalResponse, AmbulanceResponse]:
    hospitals = hospital_repository.list_hospitals(connection)
    if not hospitals:
        raise NoCapableHospitalError("No hospitals registered in the network.")

    available_ambulances = ambulance_repository.list_available_ambulances(connection)
    if not available_ambulances:
        raise NoAvailableAmbulanceError()

    required_specialist = EMERGENCY_SPECIALIST_MAP[sos_payload.emergency_type]

    hospitals_by_distance = sorted(
        hospitals,
        key=lambda hosp: calculate_haversine_km(
            sos_payload.pickup_lat, sos_payload.pickup_lng, hosp.lat, hosp.lng
        ),
    )

    matched_hospital: HospitalResponse | None = None
    matched_hospital_distance_km = 0.0
    skipped_reasons: list[str] = []

    for hospital in hospitals_by_distance:
        distance_km = calculate_haversine_km(
            sos_payload.pickup_lat, sos_payload.pickup_lng, hospital.lat, hospital.lng
        )
        ineligibility_reasons = _evaluate_hospital_eligibility(
            hospital, required_specialist, sos_payload.severity
        )
        if not ineligibility_reasons:
            matched_hospital = hospital
            matched_hospital_distance_km = distance_km
            break

        skipped_reasons.append(
            f"{hospital.name} ({distance_km:.1f} km): {', '.join(ineligibility_reasons)}"
        )

    if matched_hospital is None:
        raise NoCapableHospitalError(
            f"No hospital with {required_specialist} capability and required beds is available."
        )

    nearest_ambulance = min(
        available_ambulances,
        key=lambda amb: calculate_haversine_km(
            sos_payload.pickup_lat, sos_payload.pickup_lng, amb.lat, amb.lng
        ),
    )
    ambulance_to_pickup_km = calculate_haversine_km(
        sos_payload.pickup_lat,
        sos_payload.pickup_lng,
        nearest_ambulance.lat,
        nearest_ambulance.lng,
    )
    total_eta_minutes = round(
        estimate_eta_minutes(ambulance_to_pickup_km)
        + estimate_eta_minutes(matched_hospital_distance_km),
        1,
    )

    # Provisionally lock 1 ICU bed for Critical cases (or General bed if Moderate without ICU)
    if matched_hospital.icu_beds > 0:
        bed_delta = HospitalBedUpdateRequest(icu_beds_delta=-1)
    else:
        bed_delta = HospitalBedUpdateRequest(general_beds_delta=-1)

    locked_hospital = hospital_repository.adjust_hospital_resources(
        connection, matched_hospital.id, bed_delta
    )

    skipped_reason_text = "; ".join(skipped_reasons) if skipped_reasons else None

    created_request = emergency_repository.create_emergency_request(
        connection=connection,
        emergency_type=sos_payload.emergency_type,
        severity=sos_payload.severity,
        pickup_lat=sos_payload.pickup_lat,
        pickup_lng=sos_payload.pickup_lng,
        hospital_id=locked_hospital.id,
        ambulance_id=nearest_ambulance.id,
        skipped_hospital_reason=skipped_reason_text,
        eta_minutes=total_eta_minutes,
    )

    dispatched_ambulance = ambulance_repository.assign_ambulance_to_request(
        connection=connection,
        ambulance_id=nearest_ambulance.id,
        request_id=created_request.id,
    )

    logger.info(
        "Dispatched request_id=%d ambulance=%s to hospital=%s (skipped=%s)",
        created_request.id,
        dispatched_ambulance.vehicle_no,
        locked_hospital.name,
        skipped_reason_text or "none",
    )
    return created_request, locked_hospital, dispatched_ambulance
