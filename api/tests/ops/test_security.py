"""Security headers, safe download names, hardened feed parsing, docs off."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from defusedxml import DefusedXmlException
from httpx import AsyncClient

from src.ingestion.service import _parse_eu_xml, _parse_un_xml
from src.ops import attachment

API = Path(__file__).resolve().parents[2]


async def test_api_responses_carry_security_headers(client: AsyncClient) -> None:
    headers = (await client.get("/health")).headers
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-frame-options"] == "DENY"
    assert headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in headers["content-security-policy"]


async def test_docs_keep_working_outside_production(client: AsyncClient) -> None:
    response = await client.get("/docs")
    assert response.status_code == 200
    assert "content-security-policy" not in response.headers


@pytest.mark.parametrize(
    ("name", "fallback"),
    [
        ("screening-portofoliu-20261213-1015.xlsx",
         "screening-portofoliu-20261213-1015.xlsx"),
        ('evil".xlsx\r\nSet-Cookie: x=1', "evil_.xlsxSet-Cookie_x_1"),
        ("screening-Asigurări Ţară.xlsx", "screening-Asigurari_Tara.xlsx"),
        ("„”.xlsx", "xlsx"),
    ],
)  # fmt: skip
def test_download_names_cannot_break_the_header(name: str, fallback: str) -> None:
    value = attachment(name)
    assert "\r" not in value and "\n" not in value
    assert value.startswith(f"attachment; filename=\"{fallback}\"; filename*=UTF-8''")
    assert value.count('"') == 2


_ENTITY = """<?xml version="1.0"?>
<!DOCTYPE x [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;">]>
<export>&b;</export>"""
_EXTERNAL = """<?xml version="1.0"?>
<!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]>
<CONSOLIDATED_LIST>&e;</CONSOLIDATED_LIST>"""


def test_feeds_with_entities_are_refused() -> None:
    with pytest.raises(DefusedXmlException):
        _parse_eu_xml(_ENTITY)
    with pytest.raises(DefusedXmlException):
        _parse_un_xml(_EXTERNAL)


def test_production_publishes_no_api_docs() -> None:
    env = {
        **os.environ,
        "ENVIRONMENT": "production",
        "DATABASE_URL": "postgresql+asyncpg://u:Strong-Test-Pw-1@db:5432/x",
        "DEBUG": "false",
    }
    code = (
        "from src.main import app;"
        "assert app.docs_url is None and app.openapi_url is None, app.docs_url"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=API, env=env, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr[-500:]
