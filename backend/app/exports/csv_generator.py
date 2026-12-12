"""CSV export for CVE data: the Excel data sheet as CSV that opens directly in Microsoft Excel."""

import csv
from datetime import datetime
from io import StringIO

from .excel_generator import EXPIRY_KEY, JUSTIFICATION_KEY, TRANSLATIONS, responsibility_label

# The two RA columns exist only for the Excel import round trip; CSV is read-only.
_IMPORT_ONLY_KEYS = {JUSTIFICATION_KEY, EXPIRY_KEY}

# Multi-value cells (components, images) are joined with this separator.
LIST_SEPARATOR = "; "

# Excel opens a double-clicked CSV with the system locale's list and decimal separators,
# so each language uses its locale's convention (German Excel: ";" and ",").
_DIALECTS = {
    "de": {"delimiter": ";", "decimal": ","},
    "en": {"delimiter": ",", "decimal": "."},
}

# Excel detects UTF-8 only with a byte order mark; without it umlauts are garbled.
CSV_ENCODING = "utf-8-sig"

# Spreadsheet apps evaluate cells starting with these characters as formulas (CSV injection).
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _csv_headers(lang: str) -> list[str]:
    localized = TRANSLATIONS.get(lang, TRANSLATIONS["de"])["columns"]
    english = TRANSLATIONS["en"]["columns"]
    return [
        name for (name, _), (en_name, _) in zip(localized, english, strict=True) if en_name not in _IMPORT_ONLY_KEYS
    ]


def _safe_text(value: str) -> str:
    """Neutralize formula-like text (OWASP CSV injection guidance: prefix with a quote)."""
    if value.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


def _number(value: float, digits: int, decimal: str) -> str:
    # Fixed-point: str(float) would emit scientific notation (4e-05) for tiny EPSS values.
    return f"{value:.{digits}f}".replace(".", decimal)


def _date(value) -> str:
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d")
    return str(value or "")


def generate_cve_csv(rows: list[dict], lang: str = "de") -> bytes:
    """Render export rows (prepared like the Excel rows) as UTF-8 CSV with byte order mark.

    Column order matches the Excel data sheet minus the import-only RA columns.
    Delimiter and decimal separator follow `lang` (see `_DIALECTS`).
    CVSS has one decimal, EPSS is a 0..1 fraction with five decimals (FIRST's precision).
    """
    t = TRANSLATIONS.get(lang, TRANSLATIONS["de"])
    dialect = _DIALECTS.get(lang, _DIALECTS["de"])
    severity_labels = t["severity_labels"]
    priority_labels = t["priority_labels"]
    ra_status_labels = t["ra_status_labels"]
    signal_labels = t["signal_labels"]

    buffer = StringIO()
    writer = csv.writer(buffer, delimiter=dialect["delimiter"])
    writer.writerow(_csv_headers(lang))
    for row in rows:
        image_names = row.get("image_names") or []
        components = row.get("components") or []
        priority = row.get("priority_level") or ""
        ra_status = row.get("risk_acceptance_status") or ""
        values = [
            _safe_text(row.get("cve_id", "")),
            severity_labels.get(row.get("severity", 0), severity_labels[0]),
            _number(row.get("cvss") or 0, 1, dialect["decimal"]),
            _number(row.get("epss_probability") or 0, 5, dialect["decimal"]),
            _safe_text(LIST_SEPARATOR.join(components)),
            t["yes"] if row.get("fixable") else t["no"],
            _safe_text(row.get("fixed_by") or ""),
            len(image_names),
            _safe_text(LIST_SEPARATOR.join(image_names)),
            _date(row.get("first_seen")),
            _date(row.get("published_on")),
            priority_labels.get(priority, priority),
            ra_status_labels.get(ra_status, ra_status),
            signal_labels[row.get("is_kev")],
            signal_labels[row.get("known_ransomware_campaign")],
            responsibility_label(t, row.get("responsibility")),
        ]
        writer.writerow(values)
    return buffer.getvalue().encode(CSV_ENCODING)
