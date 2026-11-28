import json
import sqlite3

from exceptions import InvalidStateTransitionError, ResourceNotFoundError
from schemas import HospitalBedUpdateRequest, HospitalResponse, HospitalType


def _row_to_hospital(row: sqlite3.Row) -> HospitalResponse:
    return HospitalResponse(
        id=row["id"],
        name=row["name"],
        type=HospitalType(row["type"]),
        lat=row["lat"],
        lng=row["lng"],
        icu_beds=row["icu_beds"],
        general_beds=row["general_beds"],
        ventilators=row["ventilators"],
        specialists=json.loads(row["specialists"]),
    )


def list_hospitals(connection: sqlite3.Connection) -> list[HospitalResponse]:
    rows = connection.execute("SELECT * FROM hospitals ORDER BY id ASC").fetchall()
    return [_row_to_hospital(row) for row in rows]


def get_hospital_by_id(connection: sqlite3.Connection, hospital_id: int) -> HospitalResponse:
    row = connection.execute("SELECT * FROM hospitals WHERE id = ?", (hospital_id,)).fetchone()
    if row is None:
        raise ResourceNotFoundError("Hospital", hospital_id)
    return _row_to_hospital(row)


def adjust_hospital_resources(
    connection: sqlite3.Connection,
    hospital_id: int,
    payload: HospitalBedUpdateRequest,
) -> HospitalResponse:
    hospital = get_hospital_by_id(connection, hospital_id)
    next_icu = hospital.icu_beds + payload.icu_beds_delta
    next_general = hospital.general_beds + payload.general_beds_delta
    next_ventilators = hospital.ventilators + payload.ventilators_delta

    if next_icu < 0 or next_general < 0 or next_ventilators < 0:
        raise InvalidStateTransitionError(
            "Hospital bed or ventilator count cannot drop below zero."
        )

    connection.execute(
        """
        UPDATE hospitals
        SET icu_beds = ?, general_beds = ?, ventilators = ?
        WHERE id = ?
        """,
        (next_icu, next_general, next_ventilators, hospital_id),
    )
    return get_hospital_by_id(connection, hospital_id)
