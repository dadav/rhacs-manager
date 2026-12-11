"""Footer page numbers of the CVE PDF report match the real page count."""

import re
from io import BytesIO

import pytest
from pypdf import PdfReader

from app.exports.pdf_generator import TRANSLATIONS, generate_cve_pdf


def _cve(cve_id: str, components: int = 1, deployments: int = 1) -> dict:
    return {
        "cve_id": cve_id,
        "severity": 4,
        "cvss": 9.8,
        "epss_probability": 0.5,
        "fixable": True,
        "fixed_by": "2.0.0",
        "is_kev": None,
        "known_ransomware_campaign": None,
        "components": [
            {"component_name": f"lib-{i}", "component_version": "1.0", "fixed_by": "2.0", "operating_system": "rhel"}
            for i in range(components)
        ],
        "deployments": [
            {
                "deployment_name": f"app-{i}",
                "namespace": "payments",
                "cluster_name": "cluster-a",
                "image_name": "reg/app:1",
            }
            for i in range(deployments)
        ],
    }


CASES = {
    "empty": [],
    "short": [_cve("CVE-2024-0001")],
    "several": [_cve(f"CVE-2024-000{i}") for i in range(1, 4)],
    "long_tables": [_cve("CVE-2024-0001", components=120, deployments=90), _cve("CVE-2024-0002")],
}


def _footers(pdf_bytes: bytes, page_label: str) -> list[list[tuple[str, str]]]:
    reader = PdfReader(BytesIO(pdf_bytes))
    pattern = re.compile(rf"{page_label}\s+(\S+)\s*/\s*(\S+)")
    return [pattern.findall(page.extract_text()) for page in reader.pages]


@pytest.mark.parametrize("lang", ["de", "en"])
@pytest.mark.parametrize("case", list(CASES))
def test_every_page_footer_shows_its_number_and_the_real_total(case, lang):
    pdf_bytes = generate_cve_pdf(CASES[case], lang=lang)

    footers = _footers(pdf_bytes, TRANSLATIONS[lang]["page_label"])

    total = str(len(footers))
    assert footers == [[(str(i), total)] for i in range(1, len(footers) + 1)]
    assert b"{nb}" not in pdf_bytes


def test_long_tables_spill_over_more_pages_than_one_per_cve():
    cves = CASES["long_tables"]

    pages = len(PdfReader(BytesIO(generate_cve_pdf(cves, lang="en"))).pages)

    assert pages > len(cves) + 1
