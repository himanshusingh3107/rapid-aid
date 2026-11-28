import asyncio
import os
import tempfile
from collections.abc import Generator
from typing import Any

import httpx
import pytest

from config import get_settings
from database import reset_database
from main import app
from services.websocket_manager import WebSocketConnectionManager


class _FakeWebSocket:
    def __init__(self) -> None:
        self.accepted = False
        self.sent_messages: list[dict[str, Any]] = []

    async def accept(self) -> None:
        self.accepted = True

    async def send_json(self, data: dict[str, Any]) -> None:
        self.sent_messages.append(data)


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
    async def _run() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            health = await client.get("/api/health")
            assert health.status_code == 200
            assert health.json() == {"status": "healthy"}

            state_resp = await client.get("/api/state")
            assert state_resp.status_code == 200
            state_data = state_resp.json()
            assert len(state_data["hospitals"]) == 4
            assert len(state_data["ambulances"]) == 3
            assert state_data["requests"] == []

    asyncio.run(_run())


def test_capability_matching_skips_full_closer_hospital() -> None:
    async def _run() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            sos_resp = await client.post(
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

            hospitals = (await client.get("/api/hospitals")).json()
            apex = next(hosp for hosp in hospitals if hosp["id"] == 2)
            assert apex["icu_beds"] == 3

    asyncio.run(_run())


def test_vitals_status_and_bed_toggle_validation() -> None:
    async def _run() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            sos_resp = await client.post(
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

            vitals_resp = await client.post(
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

            status_resp = await client.post(
                f"/api/requests/{request_id}/status",
                json={"status": "PATIENT_PICKED_UP"},
            )
            assert status_resp.status_code == 200
            assert status_resp.json()["status"] == "PATIENT_PICKED_UP"

            invalid_bed_resp = await client.patch(
                "/api/hospitals/1/beds",
                json={"icu_beds_delta": -1},
            )
            assert invalid_bed_resp.status_code == 422

            valid_bed_resp = await client.patch(
                "/api/hospitals/1/beds",
                json={"icu_beds_delta": 2, "ventilators_delta": 1},
            )
            assert valid_bed_resp.status_code == 200
            assert valid_bed_resp.json()["icu_beds"] == 2
            assert valid_bed_resp.json()["ventilators"] == 1

    asyncio.run(_run())


def test_websocket_manager_broadcast_and_demo_reset() -> None:
    async def _run() -> None:
        manager = WebSocketConnectionManager()
        fake_ws = _FakeWebSocket()
        await manager.connect(fake_ws)  # type: ignore[arg-type]
        assert fake_ws.accepted is True

        await manager.broadcast("sos_created", {"id": 1})
        assert fake_ws.sent_messages == [{"event": "sos_created", "payload": {"id": 1}}]
        manager.disconnect(fake_ws)  # type: ignore[arg-type]

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            await client.post(
                "/api/sos",
                json={
                    "emergency_type": "Trauma",
                    "severity": "Critical",
                    "pickup_lat": 28.6315,
                    "pickup_lng": 77.2167,
                },
            )
            reset_resp = await client.post("/api/reset")
            assert reset_resp.status_code == 200
            reset_state = reset_resp.json()["state"]
            assert reset_state["requests"] == []
            assert all(amb["status"] == "AVAILABLE" for amb in reset_state["ambulances"])

    asyncio.run(_run())
