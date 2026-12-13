"""Start-up checks for production settings."""

import pytest

from src import config
from src.config import Settings

STRONG = "postgresql+asyncpg://padrom:Xk3%25vQ9pLm@db:5432/padrom"


def _settings(**values: object) -> Settings:
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def test_development_accepts_the_defaults() -> None:
    assert _settings().production_problems() == []


def test_production_refuses_the_default_password() -> None:
    problems = _settings(environment="production").production_problems()
    assert problems == ["DATABASE_URL uses a missing or default password"]


def test_production_refuses_a_missing_password() -> None:
    s = _settings(
        environment="production",
        database_url="postgresql+asyncpg://padrom@db:5432/padrom",
    )
    assert "DATABASE_URL uses a missing or default password" in s.production_problems()


def test_production_refuses_debug_and_plain_http_feeds() -> None:
    problems = _settings(
        environment="production",
        database_url=STRONG,
        debug=True,
        un_list_url="http://mirror.example/un.xml",
    ).production_problems()
    assert len(problems) == 2


def test_production_with_a_real_password_is_fine() -> None:
    assert (
        _settings(environment="production", database_url=STRONG).production_problems()
        == []
    )


def test_start_up_error_does_not_show_the_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:padrom@db/x")
    monkeypatch.setenv("DEBUG", "true")
    with pytest.raises(config.UnsafeSettingsError) as error:
        config._load()
    assert "padrom" not in str(error.value)
    assert "DEBUG" in str(error.value)


def test_the_password_is_not_shown() -> None:
    s = _settings(database_url=STRONG)
    assert "Xk3" not in repr(s)
    assert "Xk3" not in str(s.model_dump())
