"""The API image must be able to migrate its database.

Docker cannot run in every test environment, so this checks the build inputs:
the Dockerfile copies the migrations and .dockerignore does not drop them.
"""

import fnmatch
from pathlib import Path

API = Path(__file__).resolve().parents[1]


def _ignore_patterns() -> list[str]:
    lines = (API / ".dockerignore").read_text().splitlines()
    return [ln.strip() for ln in lines if ln.strip() and not ln.startswith("#")]


def _ignored(path: str, patterns: list[str]) -> bool:
    """Docker's rules, simplified: a pattern matches the path or a parent."""
    parts = path.split("/")
    prefixes = ["/".join(parts[: i + 1]) for i in range(len(parts))]
    ignored = False
    for raw in patterns:
        negate = raw.startswith("!")
        pattern = raw.lstrip("!").rstrip("/")
        if any(fnmatch.fnmatchcase(p, pattern) for p in prefixes):
            ignored = not negate
    return ignored


def test_migrations_are_in_the_build_context() -> None:
    patterns = _ignore_patterns()
    versions = sorted((API / "alembic" / "versions").glob("*.py"))
    assert versions, "no migrations found"
    for migration in [*versions, API / "alembic" / "env.py", API / "alembic.ini"]:
        relative = migration.relative_to(API).as_posix()
        assert not _ignored(relative, patterns), f"{relative} is excluded"


def test_dockerfile_copies_the_migrations() -> None:
    dockerfile = (API / "docker" / "Dockerfile").read_text()
    assert "COPY alembic/ ./alembic/" in dockerfile
    assert "COPY alembic.ini ./" in dockerfile


def test_the_check_would_catch_the_old_bug() -> None:
    assert _ignored("alembic/versions/0001_init.py", ["alembic/versions/"])
