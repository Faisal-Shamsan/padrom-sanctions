from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",  # silently drop any env vars not declared here
    )

    database_url: str = "postgresql+asyncpg://padrom:padrom@localhost:5432/padrom"
    cors_origins: list[str] = ["http://localhost:3000"]
    debug: bool = False
    screening_threshold: float = 0.85

    # Batch screening (ADR 0005)
    batch_max_file_mb: int = 10
    batch_max_rows: int = 50_000
    batch_chunk_size: int = 500
    batch_worker_enabled: bool = True  # tests disable it and drive jobs directly
    batch_poll_interval_s: float = 2.0
    batch_stale_after_s: int = 120  # RUNNING with no heartbeat for this long -> requeue
    batch_unstarted_ttl_hours: int = 24  # uploaded-but-never-started batches are purged
    list_max_age_days: int = 7  # older lists produce a stale-list warning


# Single import target throughout the codebase: `from src.config import settings`
settings = Settings()
