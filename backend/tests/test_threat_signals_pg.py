"""Threat-signal selection (CISA KEV, ransomware), executed against a real PostgreSQL.

Same throwaway-schema pattern as tests/test_effective_scores_pg.py: the minimal
StackRox tables are created in a fresh schema inside one transaction that is
rolled back afterwards. Skipped when no PostgreSQL is reachable at
STACKROX_TEST_DB_URL (default: the local dev app DB; nothing persists).

Per CVE and independently per flag: newest non-NULL value by images_v2.scan_scantime,
dated rows before undated ones, ties OR-ed, v2-model rows of every feed only.
"""

import os
import uuid
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.stackrox import threat_signals

PG_URL = os.environ.get("STACKROX_TEST_DB_URL", "postgresql+asyncpg://postgres@localhost/rhacs_manager")
SCHEMA_SQL = (Path(__file__).parent / "fixtures" / "stackrox_min_schema.sql").read_text()

OLD = datetime(2026, 10, 1, 8, 0)
NEW = datetime(2026, 11, 27, 8, 0)

# images_v2.id -> scan_scantime (None = never dated)
IMAGES = {"img-old": OLD, "img-new": NEW, "img-twin": NEW, "img-undated": None, "img-undated-2": None}

# (cve, image id or None for a legacy-model row, origin, is_kev, known_ransomware_campaign)
ROWS = [
    # Newest scan wins even when it clears the flag.
    ("CVE-NEWER-WINS", "img-old", 7, True, None),
    ("CVE-NEWER-WINS", "img-new", 7, False, None),
    # A NULL on the newest image is not a value: the newest non-NULL row decides.
    ("CVE-NULL-NEWEST", "img-old", 7, True, None),
    ("CVE-NULL-NEWEST", "img-new", 7, None, None),
    # Rows tied at the newest scan time: bool_or.
    ("CVE-TIE", "img-new", 7, False, False),
    ("CVE-TIE", "img-twin", 4, True, True),
    # Dated rows precede undated ones, however old.
    ("CVE-DATED", "img-old", 7, False, None),
    ("CVE-DATED", "img-undated", 7, True, None),
    # Only undated rows: they tie with each other.
    ("CVE-UNDATED", "img-undated", 7, False, None),
    ("CVE-UNDATED", "img-undated-2", 7, True, None),
    # Each flag picks its own newest row.
    ("CVE-PER-FLAG", "img-new", 7, True, None),
    ("CVE-PER-FLAG", "img-old", 7, False, True),
    # No eligible value at all: unknown.
    ("CVE-ALL-NULL", "img-new", 7, None, None),
    # Pre-4.11.6 rows without a feed still count (no origin filter).
    ("CVE-NO-ORIGIN", "img-old", None, True, False),
    # Legacy-model rows are ignored: legacy-only CVEs stay unknown.
    ("CVE-LEGACY", None, 7, True, True),
]


async def _seed(session: AsyncSession) -> None:
    for image_id, scanned in IMAGES.items():
        await session.execute(
            text("INSERT INTO images_v2 (id, digest, scan_scantime) VALUES (:id, :digest, :scanned)"),
            {"id": image_id, "digest": f"sha256:{image_id}", "scanned": scanned},
        )
    for i, (cve, image_id, origin, kev, ransomware) in enumerate(ROWS):
        await session.execute(
            text(
                "INSERT INTO image_cves_v2 (id, imageid, imageidv2, cvebaseinfo_cve, origin, "
                "cvebaseinfo_cisakev, cvebaseinfo_knownransomwarecampaign) "
                "VALUES (:id, :imageid, :v2, :cve, :origin, :kev, :ransomware)"
            ),
            {
                "id": f"row-{i}",
                "imageid": "sha256:legacy" if image_id is None else None,
                "v2": image_id,
                "cve": cve,
                "origin": origin,
                "kev": kev,
                "ransomware": ransomware,
            },
        )


@pytest.fixture
async def snapshot():
    engine = create_async_engine(PG_URL, poolclass=NullPool, connect_args={"timeout": 3})
    try:
        conn = await engine.connect()
    except Exception as exc:  # noqa: BLE001 - any connection problem means "no test database"
        await engine.dispose()
        pytest.skip(f"PostgreSQL not reachable at {PG_URL}: {exc}")
    schema = f"ts_test_{uuid.uuid4().hex[:12]}"
    trans = await conn.begin()
    try:
        await conn.execute(text(f"CREATE SCHEMA {schema}"))
        await conn.execute(text(f"SET LOCAL search_path TO {schema}"))
        for statement in SCHEMA_SQL.split(";"):
            if "CREATE TABLE" in statement:
                await conn.execute(text(statement))
        session = AsyncSession(bind=conn)
        await _seed(session)
        yield await threat_signals.refresh_threat_signals(session)
    finally:
        await trans.rollback()
        await conn.close()
        await engine.dispose()


@pytest.mark.parametrize(
    ("cve_id", "is_kev", "ransomware"),
    [
        ("CVE-NEWER-WINS", False, None),
        ("CVE-NULL-NEWEST", True, None),
        ("CVE-TIE", True, True),
        ("CVE-DATED", False, None),
        ("CVE-UNDATED", True, None),
        ("CVE-PER-FLAG", True, True),
        ("CVE-ALL-NULL", None, None),
        ("CVE-NO-ORIGIN", True, False),
        ("CVE-LEGACY", None, None),
    ],
)
async def test_flag_selection(snapshot, cve_id, is_kev, ransomware):
    assert snapshot.get(cve_id) == threat_signals.ThreatSignal(is_kev=is_kev, known_ransomware_campaign=ransomware)


async def test_published_sets(snapshot):
    assert snapshot.kev_cve_ids == frozenset(
        {"CVE-NULL-NEWEST", "CVE-TIE", "CVE-UNDATED", "CVE-PER-FLAG", "CVE-NO-ORIGIN"}
    )
    assert snapshot.ransomware_cve_ids == frozenset({"CVE-TIE", "CVE-PER-FLAG"})
    # Fully unknown CVEs are not stored at all.
    assert "CVE-ALL-NULL" not in snapshot.signals and "CVE-LEGACY" not in snapshot.signals
