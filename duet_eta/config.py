from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    duet_api_url: str = "http://localhost:8080"
    min_floor_seconds: int = 30
    stub_eta_seconds: int = 600
    duet_timeout_seconds: float = 5.0
