from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Query
from fastapi.templating import Jinja2Templates

from database import get_db_connection
from repositories import ambulance_repository, emergency_repository, hospital_repository
from schemas import AmbulanceStatus, RequestStatus
from services.simulation_service import simulation_manager

router = APIRouter(prefix="/api/ui", tags=["UI Partials"])
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parent.parent / "templates"))

STATUS_BADGE_CLASSES: dict[RequestStatus, str] = {
    RequestStatus.REQUESTED: "bg-slate-200 text-slate-800",
    RequestStatus.AMBULANCE_DISPATCHED: "bg-amber-100 text-amber-900",
    RequestStatus.PATIENT_PICKED_UP: "bg-purple-100 text-purple-900",
    RequestStatus.EN_ROUTE_HOSPITAL: "bg-blue-100 text-blue-900",
    RequestStatus.ADMITTED: "bg-emerald-100 text-emerald-900",
}


@router.get("/panels")
async def render_ui_panels(selected_request_id: Optional[int] = Query(default=None)) -> dict[str, object]:
    with get_db_connection() as connection:
        hospitals = hospital_repository.list_hospitals(connection)
        ambulances = ambulance_repository.list_ambulances(connection)
        requests = emergency_repository.list_emergency_requests(connection)

    hosp_by_id = {h.id: h for h in hospitals}
    amb_by_id = {a.id: a for a in ambulances}

    primary_req = next((r for r in requests if r.status != RequestStatus.ADMITTED), None)
    if primary_req is None and requests:
        primary_req = requests[0]

    emt_req = next((r for r in requests if r.id == selected_request_id), None) or primary_req

    citizen_html = templates.get_template("partials/citizen_tracking.html").render(
        req=primary_req,
        hosp=hosp_by_id.get(primary_req.hospital_id) if primary_req and primary_req.hospital_id else None,
        amb=amb_by_id.get(primary_req.ambulance_id) if primary_req and primary_req.ambulance_id else None,
        badge_class=STATUS_BADGE_CLASSES.get(primary_req.status, "bg-slate-200 text-slate-800")
        if primary_req
        else "",
    )
    emt_html = templates.get_template("partials/emt_details.html").render(
        req=emt_req,
        hosp=hosp_by_id.get(emt_req.hospital_id) if emt_req and emt_req.hospital_id else None,
        amb=amb_by_id.get(emt_req.ambulance_id) if emt_req and emt_req.ambulance_id else None,
        badge_class=STATUS_BADGE_CLASSES.get(emt_req.status, "bg-slate-200 text-slate-800")
        if emt_req
        else "",
    )
    er_rows = [
        {
            "req": req,
            "hosp": hosp_by_id.get(req.hospital_id) if req.hospital_id else None,
            "amb": amb_by_id.get(req.ambulance_id) if req.ambulance_id else None,
            "badge_class": STATUS_BADGE_CLASSES.get(req.status, "bg-slate-200 text-slate-800"),
            "is_arriving_soon": req.id in simulation_manager.arriving_alert_requests,
        }
        for req in requests
    ]
    er_html = templates.get_template("partials/er_incoming.html").render(rows=er_rows)
    hospitals_html = templates.get_template("partials/hospital_cards.html").render(hospitals=hospitals)

    free_ambs = sum(1 for a in ambulances if a.status == AmbulanceStatus.AVAILABLE)
    active_reqs = sum(1 for r in requests if r.status != RequestStatus.ADMITTED)

    return {
        "kpis": {
            "icu": sum(h.icu_beds for h in hospitals),
            "vents": sum(h.ventilators for h in hospitals),
            "ambs": f"{free_ambs}/{len(ambulances)}",
            "active": active_reqs,
        },
        "has_requests": bool(requests),
        "selected_emt_id": emt_req.id if emt_req else None,
        "request_options": [
            {"id": r.id, "label": f"#{r.id} {r.emergency_type.value} ({r.status.value})"}
            for r in requests
        ],
        "citizen_tracking_html": citizen_html,
        "emt_details_html": emt_html,
        "er_incoming_html": er_html,
        "hospital_cards_html": hospitals_html,
    }
