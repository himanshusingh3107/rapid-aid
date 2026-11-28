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


def test_request_route_endpoint_and_resample(monkeypatch: pytest.MonkeyPatch) -> None:
    from services import routing_service

    async def _mock_fetch_road_route(
        waypoints: list[tuple[float, float]],
    ) -> routing_service.RoadRouteResult:
        return routing_service.RoadRouteResult(
            coordinates=[
                waypoints[0],
                (28.6340, 77.2200),
                waypoints[-1],
            ],
            distance_km=2.4,
            duration_minutes=4.5,
            is_road_route=True,
        )

    monkeypatch.setattr("routes.sos_routes.fetch_road_route", _mock_fetch_road_route)

    async def _run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            missing_resp = await client.get("/api/requests/9999/route")
            assert missing_resp.status_code == 404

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
            req_id = sos_resp.json()["id"]

            route_resp = await client.get(f"/api/requests/{req_id}/route")
            assert route_resp.status_code == 200
            route_data = route_resp.json()
            assert route_data["request_id"] == req_id
            assert route_data["is_road_route"] is True
            assert len(route_data["coordinates"]) == 3
            assert route_data["distance_km"] == 2.4

    asyncio.run(_run())

    resampled = routing_service.resample_route_points(
        [(28.6300, 77.2100), (28.6350, 77.2150), (28.6400, 77.2200)],
        num_steps=6,
    )
    assert len(resampled) == 6
    assert resampled[-1] == pytest.approx((28.6400, 77.2200))


def test_discover_hospitals_and_ui_panels(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _mock_discover(**_kwargs: object) -> list[dict[str, object]]:
        return [
            {
                "name": "Scroll Civil Hospital",
                "type": "Govt",
                "lat": 31.2510,
                "lng": 75.5510,
                "icu_beds": 0,
                "general_beds": 5,
                "ventilators": 0,
                "specialists": ["General"],
            },
            {
                "name": "Scroll Heart Institute",
                "type": "Private",
                "lat": 31.2550,
                "lng": 75.5550,
                "icu_beds": 3,
                "general_beds": 6,
                "ventilators": 2,
                "specialists": ["Cardiologist", "Trauma"],
            },
        ]

    monkeypatch.setattr("routes.hospital_routes.discover_hospitals_in_bounds", _mock_discover)

    async def _run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            discover_resp = await client.post(
                "/api/hospitals/discover",
                json={
                    "south": 31.20,
                    "west": 75.50,
                    "north": 31.30,
                    "east": 75.60,
                    "center_lat": 31.25,
                    "center_lng": 75.55,
                },
            )
            assert discover_resp.status_code == 200
            data = discover_resp.json()
            assert data["updated"] is True
            names = [h["name"] for h in data["state"]["hospitals"]]
            assert "Scroll Heart Institute" in names

            panels_resp = await client.get("/api/ui/panels")
            assert panels_resp.status_code == 200
            panels = panels_resp.json()
            assert "Scroll Heart Institute" in panels["hospital_cards_html"]
            assert panels["kpis"]["icu"] == 3

    asyncio.run(_run())
