"""CSV export: Excel data sheet columns as CSV that Excel opens directly, safe from formula injection."""

import csv
from datetime import datetime
from io import StringIO
from unittest.mock import AsyncMock

import pytest

from app.exports.csv_generator import generate_cve_csv
from app.schemas.cve import CveListItem
from app.services import cve_export_service as exports


def _row(**overrides) -> dict:
    row = {
        "cve_id": "CVE-2024-1234",
        "severity": 4,
        "cvss": 9.81,
        "epss_probability": 0.42,
        "components": ["libssl 3.0.7", "openssl 3.0.7"],
        "fixable": True,
        "fixed_by": "3.0.9",
        "image_names": ["quay.io/foo/bar:1.2", "registry.example/baz:3.0"],
        "first_seen": datetime(2024, 1, 2),
        "published_on": datetime(2024, 1, 1),
        "priority_level": "high",
        "risk_acceptance_status": "approved",
        "is_kev": True,
        "known_ransomware_campaign": None,
    }
    row.update(overrides)
    return row


def _parse(content: bytes, delimiter: str = ",") -> list[dict]:
    return list(csv.DictReader(StringIO(content.decode("utf-8-sig")), delimiter=delimiter))


def test_english_row_values():
    [parsed] = _parse(generate_cve_csv([_row()], lang="en"))
    assert parsed == {
        "CVE-ID": "CVE-2024-1234",
        "Severity": "Critical",
        "CVSS": "9.8",
        "EPSS": "0.42000",
        "Component": "libssl 3.0.7; openssl 3.0.7",
        "Fixable": "Yes",
        "Fix Version": "3.0.9",
        "Image Count": "2",
        "Image": "quay.io/foo/bar:1.2; registry.example/baz:3.0",
        "First Seen": "2024-01-02",
        "Published": "2024-01-01",
        "Priority": "High",
        "RA Status": "Approved",
        "CISA KEV": "Yes",
        "Known Ransomware Campaign": "Unknown",
        "Responsibility": "Namespace team",
    }


def test_starts_with_utf8_byte_order_mark_for_excel():
    for lang in ("de", "en"):
        assert generate_cve_csv([], lang=lang).startswith(b"\xef\xbb\xbf")


def test_german_uses_semicolon_and_decimal_comma():
    content = generate_cve_csv([_row()], lang="de")
    header_line = content.decode("utf-8-sig").splitlines()[0]
    assert header_line.startswith("CVE-ID;Schweregrad;CVSS;EPSS;")
    [parsed] = _parse(content, delimiter=";")
    assert parsed["CVSS"] == "9,8"
    assert parsed["EPSS"] == "0,42000"
    assert parsed["Komponente"] == "libssl 3.0.7; openssl 3.0.7"
    assert parsed["Schweregrad"] == "Kritisch"


def test_tiny_epss_is_not_scientific_notation():
    [parsed] = _parse(generate_cve_csv([_row(epss_probability=0.00004)], lang="en"))
    assert parsed["EPSS"] == "0.00004"


def test_german_headers_without_import_columns():
    content = generate_cve_csv([], lang="de")
    header = next(csv.reader(StringIO(content.decode("utf-8-sig")), delimiter=";"))
    assert header[:3] == ["CVE-ID", "Schweregrad", "CVSS"]
    assert "Veröffentlicht" in header
    assert not any(name.startswith("RA-Begründung") or name.startswith("RA-Ablaufdatum") for name in header)


def test_empty_optional_values():
    [parsed] = _parse(
        generate_cve_csv(
            [_row(fixable=False, fixed_by=None, priority_level="", risk_acceptance_status="", first_seen=None)],
            lang="en",
        )
    )
    assert parsed["Fixable"] == "No"
    assert parsed["Fix Version"] == ""
    assert parsed["Priority"] == ""
    assert parsed["RA Status"] == ""
    assert parsed["First Seen"] == ""


@pytest.mark.parametrize("payload", ['=HYPERLINK("x")', "+1", "-1", "@SUM(A1)"])
def test_formula_like_text_is_neutralized(payload):
    [parsed] = _parse(generate_cve_csv([_row(components=[payload], image_names=[payload])], lang="en"))
    assert parsed["Component"] == "'" + payload
    assert parsed["Image"] == "'" + payload


def test_separator_and_quotes_survive_round_trip():
    tricky = 'registry.example/a,b:"1"'
    [parsed] = _parse(generate_cve_csv([_row(image_names=[tricky])], lang="en"))
    assert parsed["Image"] == tricky


async def test_csv_endpoint_returns_attachment(team_member_client, monkeypatch):
    item = CveListItem(
        cve_id="CVE-2026-00001",
        severity=3,
        cvss=7.5,
        epss_probability=0.01,
        impact_score=0,
        fixable=True,
        fixed_by="2.0",
        affected_images=1,
        affected_deployments=1,
        first_seen=None,
    )
    monkeypatch.setattr(exports, "fetch_filtered_cves", AsyncMock(return_value=[item]))

    resp = await team_member_client.get("/api/exports/csv", params={"lang": "en"})

    assert resp.status_code == 200
    assert resp.headers["content-type"] == "text/csv; charset=utf-8"
    assert resp.headers["content-disposition"].startswith('attachment; filename="cve-export-')
    [parsed] = _parse(resp.content)
    assert parsed["CVE-ID"] == "CVE-2026-00001"
    assert parsed["Severity"] == "High"
