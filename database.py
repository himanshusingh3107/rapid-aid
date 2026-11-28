import json
import logging
import sqlite3
from collections.abc import Generator
from contextlib import contextmanager

from config import get_settings
from exceptions import DatabaseConnectionError

logger = logging.getLogger(__name__)

SEED_HOSPITALS: list[dict[str, object]] = [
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

SEED_AMBULANCES: list[dict[str, object]] = [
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


def _insert_seed_data(connection: sqlite3.Connection) -> None:
    for hospital in SEED_HOSPITALS:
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
        connection.execute(
            """
            INSERT INTO ambulances (vehicle_no, type, lat, lng, status, current_request_id)
            VALUES (?, ?, ?, ?, ?, NULL)
            """,
            (
                ambulance["vehicle_no"],
                ambulance["type"],
                ambulance["lat"],
                ambulance["lng"],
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


def reset_database(db_path: str | None = None) -> None:
    with get_db_connection(db_path) as connection:
        connection.executescript(SCHEMA_SQL)
        connection.execute("DELETE FROM emergency_requests;")
        connection.execute("DELETE FROM ambulances;")
        connection.execute("DELETE FROM hospitals;")
        connection.execute(
            "DELETE FROM sqlite_sequence WHERE name IN ('emergency_requests', 'ambulances', 'hospitals');"
        )
        _insert_seed_data(connection)
        logger.info("Reset SQLite database back to initial seed state.")
