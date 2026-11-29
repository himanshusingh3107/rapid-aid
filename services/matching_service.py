import logging
import math
import sqlite3

from config import get_settings
from exceptions import (
    InvalidStateTransitionError,
    NoAvailableAmbulanceError,
    NoCapableHospitalError,
)
from repositories import ambulance_repository, emergency_repository, hospital_repository
from schemas import (
    AmbulanceResponse,
    AmbulanceStatus,
    AmbulanceType,
    EmergencyRequestResponse,
    EmergencyType,
    HospitalBedUpdateRequest,
    HospitalResponse,
    RequestStatus,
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

    preferred_type = (
        AmbulanceType.ALS
        if sos_payload.severity == SeverityLevel.CRITICAL
        else AmbulanceType.BLS
    )
    preferred_ambulances = [amb for amb in available_ambulances if amb.type == preferred_type]
    ambulance_pool = preferred_ambulances or available_ambulances

    nearest_ambulance = min(
        ambulance_pool,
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


def upgrade_request_to_als(
    connection: sqlite3.Connection,
    request_id: int,
) -> tuple[
    EmergencyRequestResponse,
    AmbulanceResponse,
    AmbulanceResponse,
    list[HospitalResponse],
]:
    """Switch an active BLS-assigned request to ALS and ensure destination has ICU + ventilator."""
    req = emergency_repository.get_emergency_request_by_id(connection, request_id)
    if req.status == RequestStatus.ADMITTED:
        raise InvalidStateTransitionError(f"Request {request_id} is already ADMITTED.")
    if req.ambulance_id is None:
        raise InvalidStateTransitionError(f"Request {request_id} has no assigned ambulance.")

    current_amb = ambulance_repository.get_ambulance_by_id(connection, req.ambulance_id)
    if current_amb.type == AmbulanceType.ALS:
        raise InvalidStateTransitionError("Request is already assigned to an ALS unit.")

    als_candidates = [
        amb
        for amb in ambulance_repository.list_available_ambulances(connection)
        if amb.type == AmbulanceType.ALS
    ]
    if not als_candidates:
        raise NoAvailableAmbulanceError("No available ALS ambulance unit for upgrade.")

    in_transit = req.status in (RequestStatus.PATIENT_PICKED_UP, RequestStatus.EN_ROUTE_HOSPITAL)
    patient_lat = current_amb.lat if in_transit else req.pickup_lat
    patient_lng = current_amb.lng if in_transit else req.pickup_lng

    nearest_als = min(
        als_candidates,
        key=lambda amb: calculate_haversine_km(patient_lat, patient_lng, amb.lat, amb.lng),
    )

    required_specialist = EMERGENCY_SPECIALIST_MAP[req.emergency_type]
    updated_hospitals: list[HospitalResponse] = []
    target_hospital_id = req.hospital_id
    skipped_reason_text = req.skipped_hospital_reason

    current_hosp = (
        hospital_repository.get_hospital_by_id(connection, req.hospital_id)
        if req.hospital_id is not None
        else None
    )
    current_has_icu_and_vent = (
        current_hosp is not None
        and current_hosp.icu_beds > 0
        and current_hosp.ventilators > 0
        and required_specialist in current_hosp.specialists
    )

    if current_has_icu_and_vent and current_hosp is not None:
        updated_hospitals.append(
            hospital_repository.adjust_hospital_resources(
                connection,
                current_hosp.id,
                HospitalBedUpdateRequest(ventilators_delta=-1),
            )
        )
        target_hospital = current_hosp
    else:
        all_hospitals = sorted(
            hospital_repository.list_hospitals(connection),
            key=lambda hosp: calculate_haversine_km(patient_lat, patient_lng, hosp.lat, hosp.lng),
        )
        matched_hosp: HospitalResponse | None = None
        skipped_reasons: list[str] = []
        for hosp in all_hospitals:
            dist_km = calculate_haversine_km(patient_lat, patient_lng, hosp.lat, hosp.lng)
            reasons: list[str] = []
            if hosp.icu_beds <= 0:
                reasons.append("0 ICU beds")
            if hosp.ventilators <= 0:
                reasons.append("0 ventilators")
            if required_specialist not in hosp.specialists:
                reasons.append(f"missing {required_specialist} specialist")
            if not reasons:
                matched_hosp = hosp
                break
            skipped_reasons.append(f"{hosp.name} ({dist_km:.1f} km): {', '.join(reasons)}")

        if matched_hosp is None:
            raise NoCapableHospitalError(
                f"No hospital with {required_specialist} capability, ICU beds, and ventilators is available."
            )

        if current_hosp is not None and current_hosp.id != matched_hosp.id:
            release_delta = (
                HospitalBedUpdateRequest(icu_beds_delta=1)
                if current_hosp.icu_beds > 0
                else HospitalBedUpdateRequest(general_beds_delta=1)
            )
            updated_hospitals.append(
                hospital_repository.adjust_hospital_resources(connection, current_hosp.id, release_delta)
            )

        target_hospital = hospital_repository.adjust_hospital_resources(
            connection,
            matched_hosp.id,
            HospitalBedUpdateRequest(icu_beds_delta=-1, ventilators_delta=-1),
        )
        updated_hospitals.append(target_hospital)
        target_hospital_id = target_hospital.id
        skipped_reason_text = "; ".join(skipped_reasons) if skipped_reasons else None

    to_patient_km = calculate_haversine_km(patient_lat, patient_lng, nearest_als.lat, nearest_als.lng)
    to_hosp_km = calculate_haversine_km(
        patient_lat, patient_lng, target_hospital.lat, target_hospital.lng
    )
    total_eta = round(estimate_eta_minutes(to_patient_km) + estimate_eta_minutes(to_hosp_km), 1)

    freed_bls = ambulance_repository.update_ambulance_position_and_status(
        connection,
        ambulance_id=current_amb.id,
        lat=current_amb.lat,
        lng=current_amb.lng,
        status=AmbulanceStatus.AVAILABLE,
        clear_request=True,
    )
    assigned_als = ambulance_repository.assign_ambulance_to_request(
        connection,
        ambulance_id=nearest_als.id,
        request_id=req.id,
    )
    if req.status == RequestStatus.EN_ROUTE_HOSPITAL:
        assigned_als = ambulance_repository.update_ambulance_position_and_status(
            connection,
            ambulance_id=nearest_als.id,
            lat=nearest_als.lat,
            lng=nearest_als.lng,
            status=AmbulanceStatus.EN_ROUTE_HOSPITAL,
        )

    updated_req = emergency_repository.reassign_request_ambulance(
        connection,
        request_id=req.id,
        new_ambulance_id=assigned_als.id,
        eta_minutes=total_eta,
        severity=SeverityLevel.CRITICAL,
        hospital_id=target_hospital_id,
        skipped_hospital_reason=skipped_reason_text,
    )
    logger.info(
        "Upgraded request_id=%d from %s (BLS) to %s (ALS), destination=%s.",
        req.id,
        freed_bls.vehicle_no,
        assigned_als.vehicle_no,
        target_hospital.name,
    )
    return updated_req, freed_bls, assigned_als, updated_hospitals
