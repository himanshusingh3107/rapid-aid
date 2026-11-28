import json
import logging
import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from typing import TypedDict

from config import get_settings
from exceptions import DatabaseConnectionError

logger = logging.getLogger(__name__)

DEFAULT_CENTER_LAT = 28.6315
DEFAULT_CENTER_LNG = 77.2167


class HospitalSeed(TypedDict):
    name: str
    type: str
    lat: float
    lng: float
    icu_beds: int
    general_beds: int
    ventilators: int
    specialists: list[str]


class AmbulanceSeed(TypedDict):
    vehicle_no: str
    type: str
    lat: float
    lng: float
    status: str


SEED_HOSPITALS: list[HospitalSeed] = [
    {
        "name": "City Civil Hospital",
        "type": "Govt",
        "lat": 28.6328,
        "lng": 77.2195,
        "icu_beds": 0,
        "general_beds": 4,
        "ventilators": 0,
        "specialists": ["General"],
    },
    {
        "name": "Apex Trauma & Heart Center",
        "type": "Private",
        "lat": 28.6448,
        "lng": 77.2090,
        "icu_beds": 4,
        "general_beds": 8,
        "ventilators": 2,
        "specialists": ["Cardiologist", "Trauma"],
    },
    {
        "name": "Lifeline Multispeciality",
        "type": "Private",
        "lat": 28.6185,
        "lng": 77.2320,
        "icu_beds": 2,
        "general_beds": 6,
        "ventilators": 1,
        "specialists": ["Neurologist", "General"],
    },
    {
        "name": "Metro General Hospital",
        "type": "Govt",
        "lat": 28.6250,
        "lng": 77.2040,
        "icu_beds": 0,
        "general_beds": 6,
        "ventilators": 0,
        "specialists": ["General"],
    },
]

SEED_AMBULANCES: list[AmbulanceSeed] = [
    {
        "vehicle_no": "DL-01-AMB-101",
        "type": "ALS",
        "lat": 28.6365,
        "lng": 77.2245,
        "status": "AVAILABLE",
    },
    {
        "vehicle_no": "DL-01-AMB-102",
        "type": "ALS",
        "lat": 28.6220,
        "lng": 77.2120,
        "status": "AVAILABLE",
    },
    {
        "vehicle_no": "DL-01-AMB-103",
        "type": "BLS",
        "lat": 28.6410,
        "lng": 77.2290,
        "status": "AVAILABLE",
    },
]

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS hospitals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    type TEXT NOT NULL CHECK(type IN ('Govt', 'Private')),
    lat REAL NOT NULL,
    lng REAL NOT NULL,
    icu_beds INTEGER NOT NULL DEFAULT 0 CHECK(icu_beds >= 0),
    general_beds INTEGER NOT NULL DEFAULT 0 CHECK(general_beds >= 0),
    ventilators INTEGER NOT NULL DEFAULT 0 CHECK(ventilators >= 0),
    specialists TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ambulances (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vehicle_no TEXT NOT NULL UNIQUE,
    type TEXT NOT NULL CHECK(type IN ('ALS', 'BLS')),
    lat REAL NOT NULL,
    lng REAL NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('AVAILABLE', 'DISPATCHED', 'EN_ROUTE_HOSPITAL')),
    current_request_id INTEGER NULL
);

CREATE TABLE IF NOT EXISTS emergency_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    emergency_type TEXT NOT NULL CHECK(emergency_type IN ('Cardiac', 'Trauma', 'Stroke', 'General')),
    severity TEXT NOT NULL CHECK(severity IN ('Critical', 'Moderate')),
    pickup_lat REAL NOT NULL,
    pickup_lng REAL NOT NULL,
    ambulance_id INTEGER NULL,
    hospital_id INTEGER NULL,
    skipped_hospital_reason TEXT NULL,
    status TEXT NOT NULL CHECK(
        status IN (
            'REQUESTED',
            'AMBULANCE_DISPATCHED',
            'PATIENT_PICKED_UP',
            'EN_ROUTE_HOSPITAL',
            'ADMITTED'
        )
    ),
    eta_minutes REAL NOT NULL DEFAULT 0.0,
    vitals_json TEXT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    FOREIGN KEY (ambulance_id) REFERENCES ambulances(id),
    FOREIGN KEY (hospital_id) REFERENCES hospitals(id)
);
"""


@contextmanager
def get_db_connection(db_path: str | None = None) -> Generator[sqlite3.Connection, None, None]:
    resolved_path = db_path or get_settings().database_path
    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(resolved_path, check_same_thread=False, timeout=15.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON;")
        connection.execute("PRAGMA journal_mode = WAL;")
        yield connection
        connection.commit()
    except sqlite3.Error as exc:
        if connection is not None:
            connection.rollback()
        logger.exception("SQLite database error on %s", resolved_path)
        raise DatabaseConnectionError(f"Database operation failed: {exc}") from exc
    finally:
        if connection is not None:
            connection.close()


def _offset_coords(
    lat: float,
    lng: float,
    center_lat: float,
    center_lng: float,
) -> tuple[float, float]:
    if center_lat == DEFAULT_CENTER_LAT and center_lng == DEFAULT_CENTER_LNG:
        return lat, lng
    shifted_lat = max(-90.0, min(90.0, round(center_lat + (lat - DEFAULT_CENTER_LAT), 6)))
    shifted_lng = round(((center_lng + (lng - DEFAULT_CENTER_LNG) + 180.0) % 360.0) - 180.0, 6)
    return shifted_lat, shifted_lng


def _insert_seed_data(
    connection: sqlite3.Connection,
    center_lat: float = DEFAULT_CENTER_LAT,
    center_lng: float = DEFAULT_CENTER_LNG,
) -> None:
    for hospital in SEED_HOSPITALS:
        hosp_lat, hosp_lng = _offset_coords(
            hospital["lat"],
            hospital["lng"],
            center_lat,
            center_lng,
        )
        connection.execute(
            """
            INSERT INTO hospitals (name, type, lat, lng, icu_beds, general_beds, ventilators, specialists)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                hospital["name"],
                hospital["type"],
                hosp_lat,
                hosp_lng,
                hospital["icu_beds"],
                hospital["general_beds"],
                hospital["ventilators"],
                json.dumps(hospital["specialists"]),
            ),
        )

    for ambulance in SEED_AMBULANCES:
        amb_lat, amb_lng = _offset_coords(
            ambulance["lat"],
            ambulance["lng"],
            center_lat,
            center_lng,
        )
        connection.execute(
            """
            INSERT INTO ambulances (vehicle_no, type, lat, lng, status, current_request_id)
            VALUES (?, ?, ?, ?, ?, NULL)
            """,
            (
                ambulance["vehicle_no"],
                ambulance["type"],
                amb_lat,
                amb_lng,
                ambulance["status"],
            ),
        )


def initialize_database(db_path: str | None = None) -> None:
    with get_db_connection(db_path) as connection:
        connection.executescript(SCHEMA_SQL)
        existing_hospitals = connection.execute("SELECT COUNT(*) FROM hospitals").fetchone()[0]
        if existing_hospitals == 0:
            _insert_seed_data(connection)
            logger.info("Seeded initial hospitals and ambulances into SQLite database.")


def reset_database(
    db_path: str | None = None,
    center_lat: float = DEFAULT_CENTER_LAT,
    center_lng: float = DEFAULT_CENTER_LNG,
) -> None:
    with get_db_connection(db_path) as connection:
        connection.executescript(SCHEMA_SQL)
        connection.execute("DELETE FROM emergency_requests;")
        connection.execute("DELETE FROM ambulances;")
        connection.execute("DELETE FROM hospitals;")
        connection.execute(
            "DELETE FROM sqlite_sequence WHERE name IN ('emergency_requests', 'ambulances', 'hospitals');"
        )
        _insert_seed_data(connection, center_lat=center_lat, center_lng=center_lng)
        logger.info(
            "Reset SQLite database around center=(%.4f, %.4f).",
            center_lat,
            center_lng,
        )


def replace_grid_with_hospitals(
    connection: sqlite3.Connection,
    hospitals: list[HospitalSeed],
    center_lat: float,
    center_lng: float,
) -> None:
    """Replace hospitals and recenter ambulances when no active dispatch is running."""
    connection.execute("DELETE FROM emergency_requests;")
    connection.execute("DELETE FROM ambulances;")
    connection.execute("DELETE FROM hospitals;")
    connection.execute(
        "DELETE FROM sqlite_sequence WHERE name IN ('emergency_requests', 'ambulances', 'hospitals');"
    )
    for hospital in hospitals:
        connection.execute(
            """
            INSERT INTO hospitals (name, type, lat, lng, icu_beds, general_beds, ventilators, specialists)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                hospital["name"],
                hospital["type"],
                hospital["lat"],
                hospital["lng"],
                hospital["icu_beds"],
                hospital["general_beds"],
                hospital["ventilators"],
                json.dumps(hospital["specialists"]),
            ),
        )

    for ambulance in SEED_AMBULANCES:
        amb_lat, amb_lng = _offset_coords(
            ambulance["lat"],
            ambulance["lng"],
            center_lat,
            center_lng,
        )
        connection.execute(
            """
            INSERT INTO ambulances (vehicle_no, type, lat, lng, status, current_request_id)
            VALUES (?, ?, ?, ?, ?, NULL)
            """,
            (
                ambulance["vehicle_no"],
                ambulance["type"],
                amb_lat,
                amb_lng,
                ambulance["status"],
            ),
        )
