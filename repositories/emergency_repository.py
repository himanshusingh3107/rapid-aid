import json
import sqlite3

from exceptions import ResourceNotFoundError
from schemas import (
    EmergencyRequestResponse,
    EmergencyType,
    RequestStatus,
    SeverityLevel,
    VitalsPayload,
)


def _row_to_emergency_request(row: sqlite3.Row) -> EmergencyRequestResponse:
    raw_vitals = row["vitals_json"]
    parsed_vitals = VitalsPayload(**json.loads(raw_vitals)) if raw_vitals else None
    return EmergencyRequestResponse(
        id=row["id"],
        emergency_type=EmergencyType(row["emergency_type"]),
        severity=SeverityLevel(row["severity"]),
        pickup_lat=row["pickup_lat"],
        pickup_lng=row["pickup_lng"],
        ambulance_id=row["ambulance_id"],
        hospital_id=row["hospital_id"],
        skipped_hospital_reason=row["skipped_hospital_reason"],
        status=RequestStatus(row["status"]),
        eta_minutes=row["eta_minutes"],
        vitals_json=parsed_vitals,
        created_at=row["created_at"],
    )


def list_emergency_requests(connection: sqlite3.Connection) -> list[EmergencyRequestResponse]:
    rows = connection.execute(
        "SELECT * FROM emergency_requests ORDER BY id DESC"
    ).fetchall()
    return [_row_to_emergency_request(row) for row in rows]


def get_emergency_request_by_id(
    connection: sqlite3.Connection,
    request_id: int,
) -> EmergencyRequestResponse:
    row = connection.execute(
        "SELECT * FROM emergency_requests WHERE id = ?",
        (request_id,),
    ).fetchone()
    if row is None:
        raise ResourceNotFoundError("EmergencyRequest", request_id)
    return _row_to_emergency_request(row)


def create_emergency_request(
    connection: sqlite3.Connection,
    emergency_type: EmergencyType,
    severity: SeverityLevel,
    pickup_lat: float,
    pickup_lng: float,
    hospital_id: int,
    ambulance_id: int,
    skipped_hospital_reason: str | None,
    eta_minutes: float,
) -> EmergencyRequestResponse:
    cursor = connection.execute(
        """
        INSERT INTO emergency_requests (
            emergency_type,
            severity,
            pickup_lat,
            pickup_lng,
            ambulance_id,
            hospital_id,
            skipped_hospital_reason,
            status,
            eta_minutes
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            emergency_type.value,
            severity.value,
            pickup_lat,
            pickup_lng,
            ambulance_id,
            hospital_id,
            skipped_hospital_reason,
            RequestStatus.AMBULANCE_DISPATCHED.value,
            eta_minutes,
        ),
    )
    return get_emergency_request_by_id(connection, int(cursor.lastrowid))


def update_request_vitals(
    connection: sqlite3.Connection,
    request_id: int,
    vitals: VitalsPayload,
) -> EmergencyRequestResponse:
    get_emergency_request_by_id(connection, request_id)
    connection.execute(
        "UPDATE emergency_requests SET vitals_json = ? WHERE id = ?",
        (vitals.model_dump_json(), request_id),
    )
    return get_emergency_request_by_id(connection, request_id)


def update_request_status(
    connection: sqlite3.Connection,
    request_id: int,
    next_status: RequestStatus,
    eta_minutes: float | None = None,
) -> EmergencyRequestResponse:
    current = get_emergency_request_by_id(connection, request_id)
    resolved_eta = current.eta_minutes if eta_minutes is None else eta_minutes
    connection.execute(
        "UPDATE emergency_requests SET status = ?, eta_minutes = ? WHERE id = ?",
        (next_status.value, round(max(0.0, resolved_eta), 1), request_id),
    )
    return get_emergency_request_by_id(connection, request_id)


def reassign_request_ambulance(
    connection: sqlite3.Connection,
    request_id: int,
    new_ambulance_id: int,
    eta_minutes: float,
    severity: SeverityLevel | None = None,
    hospital_id: int | None = None,
    skipped_hospital_reason: str | None = None,
) -> EmergencyRequestResponse:
    current = get_emergency_request_by_id(connection, request_id)
    next_severity = severity.value if severity is not None else current.severity.value
    next_hospital_id = hospital_id if hospital_id is not None else current.hospital_id
    next_skipped = (
        skipped_hospital_reason
        if skipped_hospital_reason is not None
        else current.skipped_hospital_reason
    )
    connection.execute(
        """
        UPDATE emergency_requests
        SET ambulance_id = ?, eta_minutes = ?, severity = ?, hospital_id = ?, skipped_hospital_reason = ?
        WHERE id = ?
        """,
        (
            new_ambulance_id,
            round(max(0.0, eta_minutes), 1),
            next_severity,
            next_hospital_id,
            next_skipped,
            request_id,
        ),
    )
    return get_emergency_request_by_id(connection, request_id)
