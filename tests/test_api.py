import os
import tempfile
from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient

from config import get_settings
from database import reset_database
from main import app


@pytest.fixture(autouse=True)
def isolated_test_database() -> Generator[None, None, None]:
    temp_file = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    temp_file.close()
    os.environ["RAPID_AID_DB_PATH"] = temp_file.name
    get_settings.cache_clear()
    reset_database(temp_file.name)
    yield
    get_settings.cache_clear()
    os.environ.pop("RAPID_AID_DB_PATH", None)
    if os.path.exists(temp_file.name):
        os.remove(temp_file.name)


def test_seed_data_and_health() -> None:
    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json() == {"status": "healthy"}

        state_resp = client.get("/api/state")
        assert state_resp.status_code == 200
        state_data = state_resp.json()
        assert len(state_data["hospitals"]) == 4
        assert len(state_data["ambulances"]) == 3
        assert state_data["requests"] == []


def test_capability_matching_skips_full_closer_hospital() -> None:
    with TestClient(app) as client:
        sos_resp = client.post(
            "/api/sos",
            json={
                "emergency_type": "Cardiac",
                "severity": "Critical",
                "pickup_lat": 28.6315,
                "pickup_lng": 77.2167,
            },
        )
        assert sos_resp.status_code == 201
        created = sos_resp.json()
        assert created["status"] == "AMBULANCE_DISPATCHED"
        assert created["hospital_id"] == 2
        assert created["ambulance_id"] is not None
        assert created["skipped_hospital_reason"] is not None
        assert "City Civil Hospital" in created["skipped_hospital_reason"]

        hospitals = client.get("/api/hospitals").json()
        apex = next(hosp for hosp in hospitals if hosp["id"] == 2)
        assert apex["icu_beds"] == 3


def test_vitals_status_and_bed_toggle_validation() -> None:
    with TestClient(app) as client:
        sos_resp = client.post(
            "/api/sos",
            json={
                "emergency_type": "Stroke",
                "severity": "Critical",
                "pickup_lat": 28.6200,
                "pickup_lng": 77.2300,
            },
        )
        assert sos_resp.status_code == 201
        request_id = sos_resp.json()["id"]

        vitals_resp = client.post(
            f"/api/requests/{request_id}/vitals",
            json={
                "bp": "92/60",
                "pulse": 118,
                "spo2": 89,
                "gcs": 11,
                "notes": "Left-sided weakness",
            },
        )
        assert vitals_resp.status_code == 200
        assert vitals_resp.json()["vitals_json"]["spo2"] == 89

        status_resp = client.post(
            f"/api/requests/{request_id}/status",
            json={"status": "PATIENT_PICKED_UP"},
        )
        assert status_resp.status_code == 200
        assert status_resp.json()["status"] == "PATIENT_PICKED_UP"

        invalid_bed_resp = client.patch(
            "/api/hospitals/1/beds",
            json={"icu_beds_delta": -1},
        )
        assert invalid_bed_resp.status_code == 422

        valid_bed_resp = client.patch(
            "/api/hospitals/1/beds",
            json={"icu_beds_delta": 2, "ventilators_delta": 1},
        )
        assert valid_bed_resp.status_code == 200
        assert valid_bed_resp.json()["icu_beds"] == 2
        assert valid_bed_resp.json()["ventilators"] == 1


def test_websocket_sync_and_demo_reset() -> None:
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as websocket:
            initial_msg = websocket.receive_json()
            assert initial_msg["event"] == "state_sync"
            assert len(initial_msg["payload"]["hospitals"]) == 4

            sos_resp = client.post(
                "/api/sos",
                json={
                    "emergency_type": "Trauma",
                    "severity": "Critical",
                    "pickup_lat": 28.6315,
                    "pickup_lng": 77.2167,
                },
            )
            assert sos_resp.status_code == 201

            broadcast_event = websocket.receive_json()
            assert broadcast_event["event"] == "sos_created"

        reset_resp = client.post("/api/reset")
        assert reset_resp.status_code == 200
        reset_state = reset_resp.json()["state"]
        assert reset_state["requests"] == []
        assert all(amb["status"] == "AVAILABLE" for amb in reset_state["ambulances"])
