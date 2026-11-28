import logging

import httpx

from database import HospitalSeed, SEED_HOSPITALS, _offset_coords

logger = logging.getLogger(__name__)

NOMINATIM_SEARCH_URL = "https://nominatim.openstreetmap.org/search"

_CAPACITY_PROFILES: list[tuple[str, int, int, int, list[str]]] = [
    ("Govt", 0, 5, 0, ["General"]),
    ("Private", 4, 8, 2, ["Cardiologist", "Trauma"]),
    ("Private", 2, 6, 1, ["Neurologist", "General"]),
    ("Govt", 1, 6, 1, ["Cardiologist", "General"]),
    ("Private", 3, 7, 2, ["Trauma", "General"]),
    ("Private", 2, 5, 1, ["Neurologist", "Cardiologist"]),
]


def _fallback_hospitals(center_lat: float, center_lng: float) -> list[HospitalSeed]:
    result: list[HospitalSeed] = []
    for hosp in SEED_HOSPITALS:
        lat, lng = _offset_coords(hosp["lat"], hosp["lng"], center_lat, center_lng)
        result.append(
            {
                "name": hosp["name"],
                "type": hosp["type"],
                "lat": lat,
                "lng": lng,
                "icu_beds": hosp["icu_beds"],
                "general_beds": hosp["general_beds"],
                "ventilators": hosp["ventilators"],
                "specialists": list(hosp["specialists"]),
            }
        )
    return result


async def discover_hospitals_in_bounds(
    south: float,
    west: float,
    north: float,
    east: float,
    center_lat: float,
    center_lng: float,
    timeout_seconds: float = 4.0,
) -> list[HospitalSeed]:
    """Fetch real nearby hospitals within the map viewport, falling back to offset seeds."""
    params = {
        "q": "hospital",
        "format": "json",
        "limit": "8",
        "bounded": "1",
        "viewbox": f"{west},{north},{east},{south}",
    }
    headers = {"User-Agent": "RapidAid/1.0"}

    try:
        async with httpx.AsyncClient(timeout=timeout_seconds) as client:
            response = await client.get(NOMINATIM_SEARCH_URL, params=params, headers=headers)
            response.raise_for_status()
            items = response.json()

        discovered: list[HospitalSeed] = []
        seen_names: set[str] = set()
        for item in items:
            raw_name = str(item.get("display_name", "")).split(",")[0].strip()
            if not raw_name or raw_name.lower() in seen_names:
                continue
            seen_names.add(raw_name.lower())

            hosp_type, icu, general, vents, specialists = _CAPACITY_PROFILES[
                len(discovered) % len(_CAPACITY_PROFILES)
            ]
            discovered.append(
                {
                    "name": raw_name[:80],
                    "type": hosp_type,
                    "lat": round(float(item["lat"]), 6),
                    "lng": round(float(item["lon"]), 6),
                    "icu_beds": icu,
                    "general_beds": general,
                    "ventilators": vents,
                    "specialists": list(specialists),
                }
            )
            if len(discovered) >= 6:
                break

        if len(discovered) >= 2:
            return discovered
    except Exception as exc:
        logger.warning("Hospital discovery lookup failed (%s); using fallback grid.", exc)

    return _fallback_hospitals(center_lat, center_lng)
