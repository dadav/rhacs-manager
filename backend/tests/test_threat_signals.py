"""Threat-signal cache (CISA KEV, known ransomware campaign): snapshot, failures, isolation.

Real-SQL semantics (recency, ties, undated rows, legacy rows) live in
tests/test_threat_signals_pg.py.
"""

import asyncio
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import database
from app.i18n import ApiError
from app.services import cve_filter_service
from app.stackrox import effective_scores
from app.stackrox import threat_signals as ts

ROWS = [
    {"cve_id": "CVE-KEV", "is_kev": True, "known_ransomware_campaign": None},
    {"cve_id": "CVE-RANSOM", "is_kev": True, "known_ransomware_campaign": True},
    {"cve_id": "CVE-NOT", "is_kev": False, "known_ransomware_campaign": False},
    {"cve_id": "CVE-HALF", "is_kev": None, "known_ransomware_campaign": False},
    {"cve_id": "CVE-NONE", "is_kev": None, "known_ransomware_campaign": None},
]


def _result(rows: list[dict]) -> list[SimpleNamespace]:
    return [SimpleNamespace(_mapping=row) for row in rows]


def _patch_loader(monkeypatch, execute) -> None:
    """Route loads to ``execute(sql)`` without a real StackRox DB."""

    @asynccontextmanager
    async def fake_session():
        yield SimpleNamespace(execute=execute)

    monkeypatch.setattr(database, "StackRoxSessionLocal", fake_session)


@pytest.fixture(autouse=True)
def _cold_cache():
    """These tests start without a snapshot (the global conftest loads an empty one)."""
    ts.reset_threat_signals()
    yield
    ts.reset_threat_signals()


# --- snapshot -------------------------------------------------------------------


def test_snapshot_keeps_unknown_distinct_from_not_flagged():
    snapshot = ts.build_threat_signals(ROWS, loaded_at=0)

    assert snapshot.get("CVE-KEV") == ts.ThreatSignal(is_kev=True, known_ransomware_campaign=None)
    assert snapshot.get("CVE-NOT") == ts.ThreatSignal(is_kev=False, known_ransomware_campaign=False)
    assert snapshot.get("CVE-HALF") == ts.ThreatSignal(is_kev=None, known_ransomware_campaign=False)
    # All-NULL rows and CVEs absent from the data are unknown, never "not flagged".
    assert snapshot.get("CVE-NONE") == ts.UNKNOWN_SIGNAL
    assert snapshot.get("CVE-MISSING") == ts.UNKNOWN_SIGNAL
    assert snapshot.kev_cve_ids == frozenset({"CVE-KEV", "CVE-RANSOM"})
    assert snapshot.ransomware_cve_ids == frozenset({"CVE-RANSOM"})


def test_snapshot_is_immutable():
    snapshot = ts.build_threat_signals(ROWS, loaded_at=0)
    with pytest.raises(TypeError):
        snapshot.signals["CVE-NEW"] = ts.ThreatSignal(is_kev=True)  # type: ignore[index]


def test_threshold_bypass_adds_kev_only_with_snapshot():
    snapshot = ts.build_threat_signals(ROWS, loaded_at=0)

    assert cve_filter_service.threshold_bypass_ids(["CVE-P"], ["CVE-RA"], None) == {"CVE-P", "CVE-RA"}
    assert cve_filter_service.threshold_bypass_ids(["CVE-P"], ["CVE-RA"], snapshot) == {
        "CVE-P",
        "CVE-RA",
        "CVE-KEV",
        "CVE-RANSOM",
    }


def test_query_reads_only_v2_rows_of_every_feed():
    sql = " ".join(ts.THREAT_SIGNALS_SQL.split())
    assert "JOIN images_v2 iv ON iv.id = ic.imageidv2" in sql
    assert "ORDER BY scan_scantime DESC NULLS LAST" in sql
    assert "origin" not in sql
    assert "bool_or(is_kev)" in sql and "bool_or(known_ransomware_campaign)" in sql


# --- availability ---------------------------------------------------------------


async def test_cold_load_on_demand(monkeypatch):
    execute = AsyncMock(return_value=_result(ROWS))
    _patch_loader(monkeypatch, execute)

    snapshot = await ts.get_threat_signals()

    assert snapshot.get("CVE-KEV").is_kev is True
    assert execute.await_count == 1
    assert await ts.get_threat_signals() is snapshot  # served from memory afterwards
    assert execute.await_count == 1


async def test_cold_failure_is_unavailable_and_backs_off(monkeypatch):
    execute = AsyncMock(side_effect=RuntimeError("central down"))
    _patch_loader(monkeypatch, execute)

    for _ in range(3):
        with pytest.raises(ts.ThreatSignalsUnavailable) as exc:
            await ts.get_threat_signals()
        assert exc.value.reason == "not_loaded"
    assert execute.await_count == 1  # cooldown: no retry within LOAD_RETRY_SECONDS


async def test_cold_load_retries_after_cooldown(monkeypatch):
    execute = AsyncMock(side_effect=[RuntimeError("central down"), _result(ROWS)])
    _patch_loader(monkeypatch, execute)
    with pytest.raises(ts.ThreatSignalsUnavailable):
        await ts.get_threat_signals()

    monkeypatch.setattr(ts, "_last_failed_at", time.monotonic() - ts.LOAD_RETRY_SECONDS - 1)

    assert (await ts.get_threat_signals()).kev_cve_ids == frozenset({"CVE-KEV", "CVE-RANSOM"})
    assert execute.await_count == 2


async def test_concurrent_cold_loads_share_one_query(monkeypatch):
    async def slow_execute(_sql):
        await asyncio.sleep(0.05)
        return _result(ROWS)

    execute = AsyncMock(side_effect=slow_execute)
    _patch_loader(monkeypatch, execute)

    snapshots = await asyncio.gather(*(ts.get_threat_signals() for _ in range(20)))

    assert execute.await_count == 1
    assert all(s is snapshots[0] for s in snapshots)


async def test_concurrent_cold_failures_share_one_query(monkeypatch):
    async def failing_execute(_sql):
        await asyncio.sleep(0.05)
        raise RuntimeError("central down")

    execute = AsyncMock(side_effect=failing_execute)
    _patch_loader(monkeypatch, execute)

    results = await asyncio.gather(*(ts.get_threat_signals() for _ in range(20)), return_exceptions=True)

    assert [type(r).__name__ for r in results] == ["ThreatSignalsUnavailable"] * 20, results
    assert execute.await_count == 1


async def test_cold_load_is_time_bounded(monkeypatch):
    async def hanging_execute(_sql):
        await asyncio.Event().wait()

    _patch_loader(monkeypatch, AsyncMock(side_effect=hanging_execute))
    monkeypatch.setattr(ts, "LOAD_TIMEOUT_SECONDS", 0.05)

    started = time.monotonic()
    with pytest.raises(ts.ThreatSignalsUnavailable):
        await ts.get_threat_signals()
    assert time.monotonic() - started < 1


async def test_snapshot_older_than_max_age_is_unavailable():
    ts.set_threat_signals(ROWS, loaded_at=time.monotonic() - ts.MAX_AGE_SECONDS - 1)

    with pytest.raises(ts.ThreatSignalsUnavailable) as exc:
        await ts.get_threat_signals()
    assert exc.value.reason == "stale"


async def test_snapshot_within_max_age_is_served():
    ts.set_threat_signals(ROWS, loaded_at=time.monotonic() - ts.MAX_AGE_SECONDS + 5)
    assert (await ts.get_threat_signals()).get("CVE-RANSOM").known_ransomware_campaign is True


async def test_successful_refresh_recovers_from_stale_snapshot():
    ts.set_threat_signals(ROWS, loaded_at=time.monotonic() - ts.MAX_AGE_SECONDS - 1)
    with pytest.raises(ts.ThreatSignalsUnavailable):
        await ts.get_threat_signals()

    session = SimpleNamespace(execute=AsyncMock(return_value=_result(ROWS[:1])))
    await ts.refresh_threat_signals(session)

    assert (await ts.get_threat_signals()).kev_cve_ids == frozenset({"CVE-KEV"})


async def test_unknown_flags_after_success_are_not_an_outage():
    ts.set_threat_signals([])
    snapshot = await ts.get_threat_signals()
    assert snapshot.get("CVE-ANY") == ts.UNKNOWN_SIGNAL


async def test_interactive_consumers_get_localized_503(monkeypatch):
    _patch_loader(monkeypatch, AsyncMock(side_effect=RuntimeError("central down")))

    with pytest.raises(ApiError) as exc:
        await cve_filter_service.require_threat_signals()
    assert exc.value.status_code == 503
    assert "KEV" in exc.value.detail


# --- refresh loop -----------------------------------------------------------------


async def test_loop_queued_behind_failed_cold_load_observes_cooldown(monkeypatch):
    started = asyncio.Event()
    release = asyncio.Event()
    real_sleep = asyncio.sleep
    delays = []

    async def failing_execute(_sql):
        started.set()
        await release.wait()
        raise RuntimeError("central down")

    async def stop_after_first_sleep(delay):
        delays.append(delay)
        raise asyncio.CancelledError

    execute = AsyncMock(side_effect=failing_execute)
    _patch_loader(monkeypatch, execute)
    monkeypatch.setattr(ts.asyncio, "sleep", stop_after_first_sleep)
    cold_load = asyncio.create_task(ts.get_threat_signals())
    await started.wait()
    loop = asyncio.create_task(ts.run_refresh_loop())
    await real_sleep(0)
    release.set()

    with pytest.raises(ts.ThreatSignalsUnavailable):
        await cold_load
    with pytest.raises(asyncio.CancelledError):
        await loop

    assert execute.await_count == 1
    assert len(delays) == 1 and 0 < delays[0] <= ts.LOAD_RETRY_SECONDS

    # Once the cooldown expires, the background loop may recover normally.
    ts._last_failed_at = time.monotonic() - ts.LOAD_RETRY_SECONDS - 1
    execute.side_effect = None
    execute.return_value = _result(ROWS)
    with pytest.raises(asyncio.CancelledError):
        await ts.run_refresh_loop()
    assert execute.await_count == 2
    assert delays[-1] == ts.REFRESH_INTERVAL_SECONDS
    assert (await ts.get_threat_signals()).get("CVE-KEV").is_kev is True


async def test_loop_failure_keeps_last_good_snapshot_and_retries_sooner(monkeypatch):
    previous = ts.set_threat_signals(ROWS)
    _patch_loader(monkeypatch, AsyncMock(side_effect=RuntimeError("central down")))
    delays: list[float] = []

    async def stop_after_first_sleep(delay):
        delays.append(delay)
        raise asyncio.CancelledError

    monkeypatch.setattr(ts.asyncio, "sleep", stop_after_first_sleep)
    with pytest.raises(asyncio.CancelledError):
        await ts.run_refresh_loop()

    assert delays == [ts.LOAD_RETRY_SECONDS]
    assert await ts.get_threat_signals() is previous


async def test_loop_success_waits_full_interval(monkeypatch):
    _patch_loader(monkeypatch, AsyncMock(return_value=_result(ROWS)))
    delays: list[float] = []

    async def stop_after_first_sleep(delay):
        delays.append(delay)
        raise asyncio.CancelledError

    monkeypatch.setattr(ts.asyncio, "sleep", stop_after_first_sleep)
    with pytest.raises(asyncio.CancelledError):
        await ts.run_refresh_loop()

    assert delays == [ts.REFRESH_INTERVAL_SECONDS]
    assert (await ts.get_threat_signals()).ransomware_cve_ids == frozenset({"CVE-RANSOM"})


# --- independence from the effective score cache ------------------------------------


async def test_signal_failure_leaves_effective_scores_untouched(monkeypatch):
    scores = effective_scores.set_effective_scores(
        [{"cve_id": "CVE-1", "origin": 1, "severity": 2, "cvss": 5.0, "epss": 0.1}]
    )
    _patch_loader(monkeypatch, AsyncMock(side_effect=RuntimeError("central down")))

    with pytest.raises(ts.ThreatSignalsUnavailable):
        await ts.get_threat_signals()

    assert await effective_scores.effective_score_params() == scores.cve_params
    assert effective_scores._last_failed_at is None


async def test_score_failure_leaves_threat_signals_untouched(monkeypatch):
    snapshot = ts.set_threat_signals(ROWS)
    effective_scores.reset_effective_scores()

    @asynccontextmanager
    async def broken_session():
        raise RuntimeError("central down")
        yield  # pragma: no cover

    monkeypatch.setattr(database, "StackRoxSessionLocal", broken_session)
    assert await effective_scores.effective_score_params() == effective_scores._empty_params()

    assert await ts.get_threat_signals() is snapshot
    assert ts._last_failed_at is None
