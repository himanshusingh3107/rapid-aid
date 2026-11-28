from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, model_validator


class EmergencyType(str, Enum):
    CARDIAC = "Cardiac"
    TRAUMA = "Trauma"
    STROKE = "Stroke"
    GENERAL = "General"


class SeverityLevel(str, Enum):
    CRITICAL = "Critical"
    MODERATE = "Moderate"


class HospitalType(str, Enum):
    GOVT = "Govt"
    PRIVATE = "Private"


class AmbulanceType(str, Enum):
    ALS = "ALS"
    BLS = "BLS"


class AmbulanceStatus(str, Enum):
    AVAILABLE = "AVAILABLE"
    DISPATCHED = "DISPATCHED"
    EN_ROUTE_HOSPITAL = "EN_ROUTE_HOSPITAL"


class RequestStatus(str, Enum):
    REQUESTED = "REQUESTED"
    AMBULANCE_DISPATCHED = "AMBULANCE_DISPATCHED"
    PATIENT_PICKED_UP = "PATIENT_PICKED_UP"
    EN_ROUTE_HOSPITAL = "EN_ROUTE_HOSPITAL"
    ADMITTED = "ADMITTED"


class SosCreateRequest(BaseModel):
    emergency_type: EmergencyType
    severity: SeverityLevel
    pickup_lat: float = Field(ge=-90.0, le=90.0)
    pickup_lng: float = Field(ge=-180.0, le=180.0)


class VitalsPayload(BaseModel):
    bp: str = Field(min_length=3, max_length=20, description="Blood pressure e.g. 110/70")
    pulse: int = Field(ge=20, le=260, description="Heart rate in BPM")
    spo2: int = Field(ge=30, le=100, description="Oxygen saturation percentage")
    gcs: int = Field(ge=3, le=15, description="Glasgow Coma Scale score")
    notes: str = Field(default="", max_length=500)


class RequestStatusUpdate(BaseModel):
    status: RequestStatus


class HospitalBedUpdateRequest(BaseModel):
    icu_beds_delta: int = Field(default=0, ge=-20, le=20)
    general_beds_delta: int = Field(default=0, ge=-50, le=50)
    ventilators_delta: int = Field(default=0, ge=-20, le=20)

    @model_validator(mode="after")
    def validate_non_zero_delta(self) -> "HospitalBedUpdateRequest":
        if (
            self.icu_beds_delta == 0
            and self.general_beds_delta == 0
            and self.ventilators_delta == 0
        ):
            raise ValueError("At least one bed or ventilator delta must be non-zero.")
        return self


class HospitalResponse(BaseModel):
    id: int
    name: str
    type: HospitalType
    lat: float
    lng: float
    icu_beds: int
    general_beds: int
    ventilators: int
    specialists: list[str]


class AmbulanceResponse(BaseModel):
    id: int
    vehicle_no: str
    type: AmbulanceType
    lat: float
    lng: float
    status: AmbulanceStatus
    current_request_id: Optional[int] = None


class EmergencyRequestResponse(BaseModel):
    id: int
    emergency_type: EmergencyType
    severity: SeverityLevel
    pickup_lat: float
    pickup_lng: float
    ambulance_id: Optional[int] = None
    hospital_id: Optional[int] = None
    skipped_hospital_reason: Optional[str] = None
    status: RequestStatus
    eta_minutes: float
    vitals_json: Optional[VitalsPayload] = None
    created_at: str


class PlatformStateResponse(BaseModel):
    hospitals: list[HospitalResponse]
    ambulances: list[AmbulanceResponse]
    requests: list[EmergencyRequestResponse]


class ResetLocationRequest(BaseModel):
    center_lat: float = Field(ge=-90.0, le=90.0)
    center_lng: float = Field(ge=-180.0, le=180.0)


class ResetResponse(BaseModel):
    message: str
    state: PlatformStateResponse


class SimulationStartResponse(BaseModel):
    request_id: int
    message: str


class RouteResponse(BaseModel):
    request_id: int
    coordinates: list[list[float]]
    distance_km: float
    duration_minutes: float
    is_road_route: bool


class HospitalDiscoverRequest(BaseModel):
    south: float = Field(ge=-90.0, le=90.0)
    west: float = Field(ge=-180.0, le=180.0)
    north: float = Field(ge=-90.0, le=90.0)
    east: float = Field(ge=-180.0, le=180.0)
    center_lat: float = Field(ge=-90.0, le=90.0)
    center_lng: float = Field(ge=-180.0, le=180.0)


class HospitalDiscoverResponse(BaseModel):
    updated: bool
    reason: Optional[str] = None
    state: PlatformStateResponse
