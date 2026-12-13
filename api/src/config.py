from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

# Development defaults. In production the database password must be set and
# must differ from this one (checked below).
_DEV_DATABASE_URL = "postgresql+asyncpg://padrom:padrom@localhost:5432/padrom"
_DEV_PASSWORDS = frozenset({"", "padrom", "postgres", "password", "changeme"})


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",  # silently drop any env vars not declared here
    )

    # "production" turns on the start-up checks below
    environment: Literal["development", "production"] = "development"
    # Secret: holds the password; never logged or shown in a repr
    database_url: SecretStr = SecretStr(_DEV_DATABASE_URL)
    cors_origins: list[str] = ["http://localhost:3000"]
    debug: bool = False
    # json: one object per line, for log collectors. Defaults to json in
    # production and readable text in development.
    log_format: Literal["json", "text"] | None = None
    log_level: str = "INFO"
    screening_threshold: float = 0.85

    # Official list feeds (ADR 0002). Configurable so a mirror or proxy can be
    # used; the defaults are the publishers' own addresses.
    eu_list_url: str = (
        "https://webgate.ec.europa.eu/fsd/fsf/public/files/xmlFullSanctionsList_1_1/"
        "content?token=dG9rZW4tMjAxNw"
    )
    un_list_url: str = "https://scsanctions.un.org/resources/xml/en/consolidated.xml"

    # Batch screening (ADR 0005)
    batch_max_file_mb: int = 10
    batch_max_rows: int = 50_000
    batch_chunk_size: int = 500
    batch_worker_enabled: bool = True  # tests disable it and drive jobs directly
    batch_poll_interval_s: float = 2.0
    batch_stale_after_s: int = 120  # RUNNING with no heartbeat for this long -> requeue
    batch_unstarted_ttl_hours: int = 24  # uploaded-but-never-started batches are purged
    list_max_age_days: int = 7  # older lists produce a stale-list warning

    def model_post_init(self, _context: object) -> None:
        if self.log_format is None:
            self.log_format = "json" if self.environment == "production" else "text"

    def production_problems(self) -> list[str]:
        """Why these settings are unsafe in production (empty when fine)."""
        if self.environment != "production":
            return []
        problems = []
        password = make_url(self.database_url.get_secret_value()).password
        if password is None or str(password) in _DEV_PASSWORDS:
            problems.append("DATABASE_URL uses a missing or default password")
        if self.debug:
            problems.append("DEBUG logs every SQL statement, with personal data")
        if not all(
            u.startswith("https://") for u in (self.eu_list_url, self.un_list_url)
        ):
            problems.append("list feed URLs must use https")
        return problems


class UnsafeSettingsError(RuntimeError):
    """Raised at import; the message never contains a setting's value."""


def _load() -> Settings:
    loaded = Settings()
    problems = loaded.production_problems()
    if problems:
        raise UnsafeSettingsError(
            "Refusing to start in production: " + "; ".join(problems)
        )
    return loaded


# Single import target throughout the codebase: `from src.config import settings`
settings = _load()
