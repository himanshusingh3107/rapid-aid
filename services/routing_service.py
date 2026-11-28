import logging
from dataclasses import dataclass

import httpx

from services.matching_service import calculate_haversine_km, estimate_eta_minutes

logger = logging.getLogger(__name__)

OSRM_BASE_URL = "https://router.project-osrm.org/route/v1/driving"


@dataclass(frozen=True)
class RoadRouteResult:
    coordinates: list[tuple[float, float]]
    distance_km: float
    duration_minutes: float
    is_road_route: bool


def build_fallback_route(waypoints: list[tuple[float, float]]) -> RoadRouteResult:
    """Return straight-line waypoints and Haversine estimates when OSRM is unavailable."""
    if len(waypoints) < 2:
        return RoadRouteResult(
            coordinates=list(waypoints),
            distance_km=0.0,
            duration_minutes=0.0,
            is_road_route=False,
        )

    total_km = sum(
        calculate_haversine_km(lat_a, lng_a, lat_b, lng_b)
        for (lat_a, lng_a), (lat_b, lng_b) in zip(waypoints, waypoints[1:])
    )
    return RoadRouteResult(
        coordinates=list(waypoints),
        distance_km=round(total_km, 2),
        duration_minutes=estimate_eta_minutes(total_km),
        is_road_route=False,
    )


async def fetch_road_route(
    waypoints: list[tuple[float, float]],
    timeout_seconds: float = 4.0,
) -> RoadRouteResult:
    """Fetch driving route geometry from OSRM, falling back to straight-line waypoints."""
    if len(waypoints) < 2:
        return build_fallback_route(waypoints)

    coord_param = ";".join(f"{lng},{lat}" for lat, lng in waypoints)
    url = f"{OSRM_BASE_URL}/{coord_param}"
    params = {
        "overview": "full",
        "geometries": "geojson",
    }

    try:
        async with httpx.AsyncClient(timeout=timeout_seconds) as client:
            response = await client.get(url, params=params)
            response.raise_for_status()
            data = response.json()

        routes = data.get("routes") or []
        if not routes:
            return build_fallback_route(waypoints)

        best = routes[0]
        raw_coords = best.get("geometry", {}).get("coordinates") or []
        if len(raw_coords) < 2:
            return build_fallback_route(waypoints)

        lat_lng_coords = [(float(pt[1]), float(pt[0])) for pt in raw_coords]
        distance_km = round(float(best.get("distance", 0.0)) / 1000.0, 2)
        duration_minutes = round(max(0.5, float(best.get("duration", 0.0)) / 60.0), 1)
        return RoadRouteResult(
            coordinates=lat_lng_coords,
            distance_km=distance_km,
            duration_minutes=duration_minutes,
            is_road_route=True,
        )
    except Exception as exc:
        logger.warning("OSRM routing unavailable (%s); using straight-line fallback.", exc)
        return build_fallback_route(waypoints)


def resample_route_points(
    coords: list[tuple[float, float]],
    num_steps: int,
) -> list[tuple[float, float]]:
    """Sample `num_steps` evenly spaced points along a polyline by cumulative distance."""
    if num_steps <= 0 or not coords:
        return []
    if len(coords) == 1:
        return [coords[0]] * num_steps

    cumulative: list[float] = [0.0]
    for (lat_a, lng_a), (lat_b, lng_b) in zip(coords, coords[1:]):
        cumulative.append(cumulative[-1] + calculate_haversine_km(lat_a, lng_a, lat_b, lng_b))

    total_dist = cumulative[-1]
    if total_dist <= 0.0:
        return [coords[-1]] * num_steps

    sampled: list[tuple[float, float]] = []
    seg_idx = 0
    for step in range(1, num_steps + 1):
        target_dist = (step / num_steps) * total_dist
        while seg_idx < len(cumulative) - 2 and cumulative[seg_idx + 1] < target_dist:
            seg_idx += 1

        seg_start = cumulative[seg_idx]
        seg_end = cumulative[seg_idx + 1]
        seg_len = seg_end - seg_start
        ratio = 1.0 if seg_len <= 0.0 else max(0.0, min(1.0, (target_dist - seg_start) / seg_len))

        lat_a, lng_a = coords[seg_idx]
        lat_b, lng_b = coords[seg_idx + 1]
        sampled.append((
            lat_a + (lat_b - lat_a) * ratio,
            lng_a + (lng_b - lng_a) * ratio,
        ))
    return sampled
