import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


class Settings(BaseModel):
    app_name: str = "Rapid-Aid Emergency Coordination Platform"
    app_version: str = "1.0.0"
    host: str = Field(default_factory=lambda: os.getenv("RAPID_AID_HOST", "127.0.0.1"))
    port: int = Field(default_factory=lambda: int(os.getenv("RAPID_AID_PORT", "8000")))
    database_path: str = Field(
        default_factory=lambda: os.getenv("RAPID_AID_DB_PATH", str(BASE_DIR / "rapid_aid.db"))
    )
    log_level: str = Field(default_factory=lambda: os.getenv("RAPID_AID_LOG_LEVEL", "INFO").upper())
    urban_speed_kmh: float = Field(
        default_factory=lambda: float(os.getenv("RAPID_AID_URBAN_SPEED_KMH", "32.0"))
    )
    simulation_interval_seconds: float = Field(
        default_factory=lambda: float(os.getenv("RAPID_AID_SIMULATION_INTERVAL_SECONDS", "1.5"))
    )
    simulation_steps_per_leg: int = Field(
        default_factory=lambda: int(os.getenv("RAPID_AID_SIMULATION_STEPS_PER_LEG", "12"))
    )
    cors_origins: list[str] = Field(
        default_factory=lambda: [
            origin.strip()
            for origin in os.getenv("RAPID_AID_CORS_ORIGINS", "*").split(",")
            if origin.strip()
        ]
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
