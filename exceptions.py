from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse


class RapidAidError(Exception):
    def __init__(self, message: str, status_code: int = status.HTTP_400_BAD_REQUEST, error_code: str = "RAPID_AID_ERROR") -> None:
        self.message = message
        self.status_code = status_code
        self.error_code = error_code
        super().__init__(message)


class DatabaseConnectionError(RapidAidError):
    def __init__(self, message: str = "Database operation failed.") -> None:
        super().__init__(
            message=message,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            error_code="DATABASE_UNAVAILABLE",
        )


class ResourceNotFoundError(RapidAidError):
    def __init__(self, resource_name: str, resource_id: int | str) -> None:
        super().__init__(
            message=f"{resource_name} with id '{resource_id}' was not found.",
            status_code=status.HTTP_404_NOT_FOUND,
            error_code="RESOURCE_NOT_FOUND",
        )


class NoCapableHospitalError(RapidAidError):
    def __init__(self, message: str) -> None:
        super().__init__(
            message=message,
            status_code=status.HTTP_409_CONFLICT,
            error_code="NO_CAPABLE_HOSPITAL",
        )


class NoAvailableAmbulanceError(RapidAidError):
    def __init__(self, message: str = "No available ambulance units for dispatch.") -> None:
        super().__init__(
            message=message,
            status_code=status.HTTP_409_CONFLICT,
            error_code="NO_AVAILABLE_AMBULANCE",
        )


class InvalidStateTransitionError(RapidAidError):
    def __init__(self, message: str) -> None:
        super().__init__(
            message=message,
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            error_code="INVALID_STATE_TRANSITION",
        )


class SimulationConflictError(RapidAidError):
    def __init__(self, message: str) -> None:
        super().__init__(
            message=message,
            status_code=status.HTTP_409_CONFLICT,
            error_code="SIMULATION_CONFLICT",
        )


def register_exception_handlers(application: FastAPI) -> None:
    @application.exception_handler(RapidAidError)
    async def handle_rapid_aid_error(_request: Request, exc: RapidAidError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": exc.error_code,
                "detail": exc.message,
            },
        )
