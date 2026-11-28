import sqlite3

from exceptions import ResourceNotFoundError
from schemas import AmbulanceResponse, AmbulanceStatus, AmbulanceType


def _row_to_ambulance(row: sqlite3.Row) -> AmbulanceResponse:
    return AmbulanceResponse(
        id=row["id"],
        vehicle_no=row["vehicle_no"],
        type=AmbulanceType(row["type"]),
        lat=row["lat"],
        lng=row["lng"],
        status=AmbulanceStatus(row["status"]),
        current_request_id=row["current_request_id"],
    )


def list_ambulances(connection: sqlite3.Connection) -> list[AmbulanceResponse]:
    rows = connection.execute("SELECT * FROM ambulances ORDER BY id ASC").fetchall()
    return [_row_to_ambulance(row) for row in rows]


def list_available_ambulances(connection: sqlite3.Connection) -> list[AmbulanceResponse]:
    rows = connection.execute(
        "SELECT * FROM ambulances WHERE status = ? ORDER BY id ASC",
        (AmbulanceStatus.AVAILABLE.value,),
    ).fetchall()
    return [_row_to_ambulance(row) for row in rows]


def get_ambulance_by_id(connection: sqlite3.Connection, ambulance_id: int) -> AmbulanceResponse:
    row = connection.execute("SELECT * FROM ambulances WHERE id = ?", (ambulance_id,)).fetchone()
    if row is None:
        raise ResourceNotFoundError("Ambulance", ambulance_id)
    return _row_to_ambulance(row)


def assign_ambulance_to_request(
    connection: sqlite3.Connection,
    ambulance_id: int,
    request_id: int,
) -> AmbulanceResponse:
    connection.execute(
        """
        UPDATE ambulances
        SET status = ?, current_request_id = ?
        WHERE id = ?
        """,
        (AmbulanceStatus.DISPATCHED.value, request_id, ambulance_id),
    )
    return get_ambulance_by_id(connection, ambulance_id)


def update_ambulance_position_and_status(
    connection: sqlite3.Connection,
    ambulance_id: int,
    lat: float,
    lng: float,
    status: AmbulanceStatus | None = None,
    clear_request: bool = False,
) -> AmbulanceResponse:
    ambulance = get_ambulance_by_id(connection, ambulance_id)
    next_status = status.value if status is not None else ambulance.status.value
    next_request_id = None if clear_request else ambulance.current_request_id
    connection.execute(
        """
        UPDATE ambulances
        SET lat = ?, lng = ?, status = ?, current_request_id = ?
        WHERE id = ?
        """,
        (round(lat, 6), round(lng, 6), next_status, next_request_id, ambulance_id),
    )
    return get_ambulance_by_id(connection, ambulance_id)
