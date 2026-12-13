"""Short-lived, process-local RHACS facts for organization-wide UI reads."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import MappingProxyType
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ..database import StackRoxSessionLocal
from .effective_scores import effective_cve_scores
from .queries.core import get_ui_cve_facts
from .queries.fix_rollup import get_component_page_facts
from .queries.images import get_ui_image_facts
from .queries.ui_dashboard import get_dashboard_locations, get_dashboard_trend_occurrences

logger = logging.getLogger(__name__)
MAX_AGE_SECONDS = 300
REFRESH_SECONDS = 180
RETRY_SECONDS = 60
TREND_DAYS = 90
CVE_FACTS = "cves"
LOCATIONS = "dashboard_locations"
TREND = "dashboard_trend"
IMAGES = "images"
COMPONENTS = "components"

type Rows = tuple[Mapping[str, Any], ...]


@dataclass(frozen=True)
class Snapshot:
    fetched_at: float
    rows: Rows
    image_locations: Rows = ()
    trend_since: datetime | None = None

    @property
    def is_fresh(self) -> bool:
        return time.monotonic() - self.fetched_at < MAX_AGE_SECONDS


_snapshots: dict[str, Snapshot] = {}
_refresh_task: asyncio.Task[None] | None = None
_retry_at: dict[str, float] = {}


def get_snapshot(name: str) -> Snapshot | None:
    snapshot = _snapshots.get(name)
    if snapshot is None:
        return None
    age = time.monotonic() - snapshot.fetched_at
    logger.debug("ui_snapshot_read", extra={"snapshot": name, "age_seconds": age})
    return snapshot if age < MAX_AGE_SECONDS else None


def _freeze(rows: list[dict]) -> Rows:
    return tuple(
        MappingProxyType({key: tuple(value) if isinstance(value, list) else value for key, value in row.items()})
        for row in rows
    )


async def _load(session: AsyncSession, name: str, fetched_at: float) -> Snapshot:
    if name == IMAGES:
        findings, locations = await get_ui_image_facts(session)
        return Snapshot(fetched_at, findings, _freeze(locations))
    if name == TREND:
        since = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=TREND_DAYS)
        stable_since = since + timedelta(seconds=MAX_AGE_SECONDS)
        return Snapshot(
            fetched_at, _freeze(await get_dashboard_trend_occurrences(session, since, stable_since)), trend_since=since
        )
    loaders: dict[str, Callable[[AsyncSession], Awaitable[list[dict]]]] = {
        CVE_FACTS: get_ui_cve_facts,
        LOCATIONS: get_dashboard_locations,
        COMPONENTS: _load_components,
    }
    return Snapshot(fetched_at, _freeze(await loaders[name](session)))


async def _load_components(session: AsyncSession) -> list[dict]:
    return await get_component_page_facts(session, None, None)


async def _refresh_due() -> None:
    # One Central session at a time, independent publication and retry per dataset.
    for name in (CVE_FACTS, LOCATIONS, TREND, IMAGES, COMPONENTS):
        started = time.monotonic()
        previous = _snapshots.get(name)
        if started < _retry_at.get(name, 0) or (previous and started - previous.fetched_at < REFRESH_SECONDS):
            continue
        try:
            async with asyncio.timeout(MAX_AGE_SECONDS):
                async with StackRoxSessionLocal() as session:
                    replacement = await _load(session, name, started)
            duration = time.monotonic() - started
            if duration >= MAX_AGE_SECONDS:
                raise TimeoutError("Snapshot expired before publication")
        except Exception:
            _retry_at[name] = time.monotonic() + RETRY_SECONDS
            logger.exception(
                "ui_snapshot_refresh_failed",
                extra={
                    "snapshot": name,
                    "duration_seconds": time.monotonic() - started,
                    "age_seconds": time.monotonic() - previous.fetched_at if previous else None,
                },
            )
        else:
            _snapshots[name] = replacement
            _retry_at.pop(name, None)
            logger.info(
                "ui_snapshot_refreshed",
                extra={
                    "snapshot": name,
                    "duration_seconds": duration,
                    "age_seconds": duration,
                    "rows": len(replacement.rows),
                    "location_rows": len(replacement.image_locations),
                },
            )


async def refresh_ui_snapshots() -> None:
    """Load due snapshots, including first warmup, without starting the app lifespan."""
    global _refresh_task
    if _refresh_task is None or _refresh_task.done():
        _refresh_task = asyncio.create_task(_refresh_due(), name="ui-snapshot-load")
    await asyncio.shield(_refresh_task)


async def run_ui_snapshot_refresh_loop() -> None:
    try:
        while True:
            await refresh_ui_snapshots()
            now = time.monotonic()
            next_refresh = min(
                _retry_at[name] if name in _retry_at else _snapshots[name].fetched_at + REFRESH_SECONDS
                for name in (CVE_FACTS, LOCATIONS, TREND, IMAGES, COMPONENTS)
            )
            # A slow full pass must yield before starting another pass.
            await asyncio.sleep(max(1, next_refresh - now))
    finally:
        if _refresh_task is not None and not _refresh_task.done():
            _refresh_task.cancel()
            await asyncio.gather(_refresh_task, return_exceptions=True)


async def get_cached_cves(min_cvss: float, min_epss: float, always_show: set[str]) -> list[dict] | None:
    if get_snapshot(CVE_FACTS) is None:
        return None
    scores = await effective_cve_scores()
    snapshot = get_snapshot(CVE_FACTS)
    if snapshot is None:
        return None
    rows = []
    for fact in snapshot.rows:
        row = dict(fact)
        row.update(cvss=float(row["cvss"]), epss_probability=float(row["epss_probability"]))
        score = scores.get(row["cve_id"])
        if score is not None:
            row.update(severity=score.severity, cvss=score.cvss, epss_probability=score.epss)
        if row["cve_id"] in always_show or (row["cvss"] >= min_cvss and row["epss_probability"] >= min_epss):
            rows.append(row)
    # PostgreSQL DESC places NULL before non-NULL.
    rows.sort(key=lambda row: (row["severity"] is None, row["severity"] or 0, row["cvss"]), reverse=True)
    return rows
