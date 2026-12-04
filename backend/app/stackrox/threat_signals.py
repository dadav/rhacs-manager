"""CVE threat signals (CISA KEV, known ransomware campaign) from RHACS 5.0+.

RHACS 5.0 added two nullable booleans to ``image_cves_v2``:
``cvebaseinfo_cisakev`` and ``cvebaseinfo_knownransomwarecampaign``. Like scores,
they are stored per image row and only rescanned images pick up feed updates, so
this module keeps one scope-independent value per CVE and flag in process memory.

Rule (``THREAT_SIGNALS_SQL``), applied per CVE and independently per flag:
  1. v2-model rows only (``images_v2`` joined by ``imageidv2``), every feed (no
     ``origin`` filter). Legacy-only CVEs therefore stay unknown.
  2. Rows whose flag is NULL are ignored; among the rest, the rows of the most
     recently scanned image win (``scan_scantime DESC NULLS LAST``, so dated rows
     precede undated ones). Rows tied at that time: ``bool_or``.
  3. No eligible row means the flag is unknown (``None``).

The cache never decides membership or visibility and never bypasses the
CVSS/EPSS floor: callers scope and filter first and only label CVEs they already
may see or narrow them with the explicit ``kev_only`` / ``ransomware_only`` filters.

Policy isolation: only interactive views that opted in (``include_kev``) read this
module. Scheduled jobs, notifications, digests, escalations, alerts,
subscriptions and badges must never depend on it.

Failure model (unlike ``effective_scores``, which falls back to raw scores):
``get_threat_signals`` raises ``ThreatSignalsUnavailable`` when no snapshot was
ever loaded (cold failure, retried at most every ``LOAD_RETRY_SECONDS``) or the
last successful refresh is older than ``MAX_AGE_SECONDS``. Unknown flags inside a
fresh snapshot are normal data, not an outage.

Each process refreshes its own copy every ``REFRESH_INTERVAL_SECONDS`` via
``run_refresh_loop`` with its own lock, independent of the score cache.
"""

import asyncio
import logging
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

REFRESH_INTERVAL_SECONDS = 300
# After a failed load, on-demand loads wait this long and the loop retries this soon.
LOAD_RETRY_SECONDS = 60
# A snapshot older than this (since its successful refresh) is not served.
MAX_AGE_SECONDS = 900
# Bounds connection acquisition plus the query for loop and on-demand loads.
LOAD_TIMEOUT_SECONDS = 30.0
# Stale-snapshot warnings are logged at most this often per process.
STALE_WARNING_INTERVAL_SECONDS = 60

THREAT_SIGNALS_SQL = """
    WITH flag_rows AS (
        SELECT ic.cvebaseinfo_cve AS cve_id,
               ic.cvebaseinfo_cisakev AS is_kev,
               ic.cvebaseinfo_knownransomwarecampaign AS known_ransomware_campaign,
               iv.scan_scantime
        FROM image_cves_v2 ic
        JOIN images_v2 iv ON iv.id = ic.imageidv2
        WHERE ic.cvebaseinfo_cve IS NOT NULL
          AND (ic.cvebaseinfo_cisakev IS NOT NULL OR ic.cvebaseinfo_knownransomwarecampaign IS NOT NULL)
    ),
    kev_ranked AS (
        SELECT cve_id, is_kev,
               rank() OVER (PARTITION BY cve_id ORDER BY scan_scantime DESC NULLS LAST) AS freshness_rank
        FROM flag_rows
        WHERE is_kev IS NOT NULL
    ),
    kev AS (
        SELECT cve_id, bool_or(is_kev) AS is_kev
        FROM kev_ranked
        WHERE freshness_rank = 1
        GROUP BY cve_id
    ),
    ransomware_ranked AS (
        SELECT cve_id, known_ransomware_campaign,
               rank() OVER (PARTITION BY cve_id ORDER BY scan_scantime DESC NULLS LAST) AS freshness_rank
        FROM flag_rows
        WHERE known_ransomware_campaign IS NOT NULL
    ),
    ransomware AS (
        SELECT cve_id, bool_or(known_ransomware_campaign) AS known_ransomware_campaign
        FROM ransomware_ranked
        WHERE freshness_rank = 1
        GROUP BY cve_id
    )
    SELECT COALESCE(k.cve_id, r.cve_id) AS cve_id,
           k.is_kev,
           r.known_ransomware_campaign
    FROM kev k
    FULL OUTER JOIN ransomware r ON r.cve_id = k.cve_id
"""


@dataclass(frozen=True)
class ThreatSignal:
    """Per-CVE flags. ``None`` means unknown (no eligible scan data), never "safe"."""

    is_kev: bool | None = None
    known_ransomware_campaign: bool | None = None


UNKNOWN_SIGNAL = ThreatSignal()


@dataclass(frozen=True)
class ThreatSignals:
    """Immutable snapshot; swapped as a whole so readers never see a half-built map.

    Callers capture one snapshot per request or job and pass it through every
    step (threshold bypass, filtering, enrichment) so results stay consistent
    even if a refresh lands mid-request.
    """

    signals: Mapping[str, ThreatSignal]
    kev_cve_ids: frozenset[str]
    ransomware_cve_ids: frozenset[str]
    loaded_at: float  # time.monotonic() of the successful refresh

    def get(self, cve_id: str) -> ThreatSignal:
        return self.signals.get(cve_id, UNKNOWN_SIGNAL)


class ThreatSignalsUnavailable(Exception):
    """No fresh snapshot: ``reason`` is ``not_loaded`` or ``stale``."""

    def __init__(self, reason: str, age_seconds: float | None = None) -> None:
        self.reason = reason
        self.age_seconds = age_seconds
        super().__init__(f"Threat signals unavailable: {reason}")


_state: ThreatSignals | None = None
_last_failed_at: float | None = None
_last_stale_warning_at: float | None = None
_load_lock = asyncio.Lock()


def _optional_bool(value: Any) -> bool | None:
    return None if value is None else bool(value)


def build_threat_signals(rows: Iterable[Mapping[str, Any]], loaded_at: float) -> ThreatSignals:
    """Build the snapshot from ``THREAT_SIGNALS_SQL`` rows (cve_id, is_kev, known_ransomware_campaign)."""
    signals: dict[str, ThreatSignal] = {}
    for row in rows:
        cve_id = row["cve_id"]
        if not cve_id:
            continue
        signal = ThreatSignal(
            is_kev=_optional_bool(row.get("is_kev")),
            known_ransomware_campaign=_optional_bool(row.get("known_ransomware_campaign")),
        )
        if signal != UNKNOWN_SIGNAL:
            signals[cve_id] = signal
    return ThreatSignals(
        signals=MappingProxyType(signals),
        kev_cve_ids=frozenset(cve_id for cve_id, s in signals.items() if s.is_kev is True),
        ransomware_cve_ids=frozenset(cve_id for cve_id, s in signals.items() if s.known_ransomware_campaign is True),
        loaded_at=loaded_at,
    )


def set_threat_signals(rows: Iterable[Mapping[str, Any]], loaded_at: float | None = None) -> ThreatSignals:
    """Replace the process-wide snapshot. Used by refreshes and tests."""
    global _state, _last_failed_at
    snapshot = build_threat_signals(rows, time.monotonic() if loaded_at is None else loaded_at)
    _state = snapshot
    _last_failed_at = None
    return snapshot


def reset_threat_signals() -> None:
    """Forget the snapshot and failure state. Tests only.

    Also replaces the lock: a contended ``asyncio.Lock`` binds to the event loop
    of its first waiter, and each test runs in a fresh loop.
    """
    global _state, _last_failed_at, _last_stale_warning_at, _load_lock
    _state = None
    _last_failed_at = None
    _last_stale_warning_at = None
    _load_lock = asyncio.Lock()


async def refresh_threat_signals(session: AsyncSession) -> ThreatSignals:
    """Recompute the snapshot from StackRox and swap it in (serialized with every other load)."""
    async with _load_lock:
        return await _refresh_unlocked(session)


async def _refresh_unlocked(session: AsyncSession) -> ThreatSignals:
    """Query and publish. Caller must hold ``_load_lock``."""
    started = time.monotonic()
    result = await session.execute(text(THREAT_SIGNALS_SQL))
    snapshot = set_threat_signals(dict(row._mapping) for row in result)
    logger.info(
        "CVE threat signals refreshed",
        extra={
            "known_cves": len(snapshot.signals),
            "kev_cves": len(snapshot.kev_cve_ids),
            "ransomware_cves": len(snapshot.ransomware_cve_ids),
            "duration_ms": round((time.monotonic() - started) * 1000),
        },
    )
    return snapshot


def _retry_delay() -> float:
    if _last_failed_at is None:
        return 0.0
    return max(0.0, _last_failed_at + LOAD_RETRY_SECONDS - time.monotonic())


async def _load_on_demand() -> ThreatSignals | None:
    """First load when a consumer runs before the refresh loop finished.

    Uses its own session so a failure never aborts the caller's transaction, and
    is bounded by ``LOAD_TIMEOUT_SECONDS``. Consumers queued behind a failed load
    see the cooldown and do not each retry the database.
    """
    global _last_failed_at
    if _retry_delay():
        return None
    from ..database import StackRoxSessionLocal

    async with _load_lock:
        if _state is not None:
            return _state
        if _retry_delay():
            return None
        try:
            async with asyncio.timeout(LOAD_TIMEOUT_SECONDS):
                async with StackRoxSessionLocal() as session:
                    return await _refresh_unlocked(session)
        except Exception:
            _last_failed_at = time.monotonic()
            logger.warning(
                "CVE threat signals could not be loaded; opted-in views answer 503",
                extra={"retry_after_seconds": LOAD_RETRY_SECONDS, "timeout_seconds": LOAD_TIMEOUT_SECONDS},
                exc_info=True,
            )
            return None


def _warn_stale(age: float) -> None:
    global _last_stale_warning_at
    now = time.monotonic()
    if _last_stale_warning_at is None or now - _last_stale_warning_at >= STALE_WARNING_INTERVAL_SECONDS:
        _last_stale_warning_at = now
        logger.warning(
            "CVE threat signal snapshot is stale; opted-in views answer 503",
            extra={"age_seconds": round(age), "max_age_seconds": MAX_AGE_SECONDS},
        )


async def get_threat_signals() -> ThreatSignals:
    """The current fresh snapshot, loading it on demand when none exists yet.

    Raises ``ThreatSignalsUnavailable`` instead of returning partial data.
    """
    snapshot = _state
    if snapshot is None:
        snapshot = await _load_on_demand()
    if snapshot is None:
        raise ThreatSignalsUnavailable("not_loaded")
    age = time.monotonic() - snapshot.loaded_at
    if age > MAX_AGE_SECONDS:
        _warn_stale(age)
        raise ThreatSignalsUnavailable("stale", age_seconds=age)
    return snapshot


async def run_refresh_loop() -> None:
    """Refresh now and then every ``REFRESH_INTERVAL_SECONDS`` (``LOAD_RETRY_SECONDS`` after a failure).

    Keeps the last good snapshot on errors; it stops being served once older than
    ``MAX_AGE_SECONDS``.
    """
    global _last_failed_at
    from ..database import StackRoxSessionLocal

    while True:
        async with _load_lock:
            # A cold load may have failed while this task waited for the lock.
            delay = _retry_delay()
            if not delay:
                delay = REFRESH_INTERVAL_SECONDS
                try:
                    async with asyncio.timeout(LOAD_TIMEOUT_SECONDS):
                        async with StackRoxSessionLocal() as session:
                            await _refresh_unlocked(session)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    delay = LOAD_RETRY_SECONDS
                    _last_failed_at = time.monotonic()
                    logger.exception(
                        "CVE threat signal refresh failed; keeping previous snapshot until it is stale",
                        extra={"has_snapshot": _state is not None, "retry_in_seconds": delay},
                    )
        await asyncio.sleep(delay)
