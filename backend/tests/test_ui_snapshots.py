import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from starlette.requests import Request

from app.services.ui_requests import is_ui_request
from app.stackrox import ui_snapshots as snapshots
from app.stackrox.effective_scores import Score


@pytest.fixture
def snapshot_state(monkeypatch):
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(snapshots, "time", SimpleNamespace(monotonic=lambda: clock.now))
    monkeypatch.setattr(snapshots, "_snapshots", {})
    monkeypatch.setattr(snapshots, "_retry_at", {})
    monkeypatch.setattr(snapshots, "_refresh_task", None)
    return clock


@pytest.mark.asyncio
async def test_refresh_coalesces_publishes_immutable_data_and_expires_at_fetch_deadline(monkeypatch, snapshot_state):
    entered, finish = asyncio.Event(), asyncio.Event()
    calls = []

    @asynccontextmanager
    async def session():
        yield object()

    async def load(_session, name, started):
        calls.append(name)
        if name == snapshots.CVE_FACTS and not finish.is_set():
            entered.set()
            await finish.wait()
        return snapshots.Snapshot(started, snapshots._freeze([{"cve_id": "CVE-A", "origin_codes": [1]}]))

    monkeypatch.setattr(snapshots, "StackRoxSessionLocal", session)
    monkeypatch.setattr(snapshots, "_load", load)
    first = asyncio.create_task(snapshots.refresh_ui_snapshots())
    await entered.wait()
    surviving = asyncio.create_task(snapshots.refresh_ui_snapshots())
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    assert snapshots.get_snapshot(snapshots.CVE_FACTS) is None
    snapshot_state.now = 1030
    finish.set()
    await surviving
    assert len(set(calls)) == len(calls) == 5
    await snapshots.refresh_ui_snapshots()
    assert len(calls) == 5
    snapshot = snapshots.get_snapshot(snapshots.CVE_FACTS)
    assert snapshot.fetched_at == 1000
    assert snapshot.rows[0]["origin_codes"] == (1,)
    with pytest.raises(TypeError):
        snapshot.rows[0]["cve_id"] = "modified"
    snapshot_state.now = 1299.999
    assert snapshots.get_snapshot(snapshots.CVE_FACTS) is snapshot
    snapshot_state.now = 1300
    assert snapshots.get_snapshot(snapshots.CVE_FACTS) is None
    assert snapshots.get_snapshot(snapshots.IMAGES) is not None


@pytest.mark.asyncio
async def test_failed_or_overlong_refresh_keeps_only_still_fresh_data(monkeypatch, snapshot_state):
    @asynccontextmanager
    async def session():
        yield object()

    async def load(_session, name, started):
        if name == snapshots.CVE_FACTS:
            raise RuntimeError("Central unavailable")
        if name == snapshots.LOCATIONS:
            snapshot_state.now = started + 300
        return snapshots.Snapshot(started, ())

    previous = snapshots.Snapshot(800, ())
    snapshots._snapshots[snapshots.CVE_FACTS] = previous
    monkeypatch.setattr(snapshots, "StackRoxSessionLocal", session)
    monkeypatch.setattr(snapshots, "_load", load)
    await snapshots.refresh_ui_snapshots()
    assert snapshots._snapshots[snapshots.CVE_FACTS] is previous
    assert snapshots.get_snapshot(snapshots.CVE_FACTS) is None
    assert snapshots.get_snapshot(snapshots.LOCATIONS) is None
    assert snapshots.get_snapshot(snapshots.TREND) is not None


@pytest.mark.asyncio
async def test_cached_cves_apply_current_scores_and_per_request_conjunctive_floor(monkeypatch, snapshot_state):
    rows = [
        {"cve_id": "CVE-A", "severity": 1, "cvss": 4.0, "epss_probability": 0.1},
        {"cve_id": "CVE-B", "severity": 3, "cvss": 9.0, "epss_probability": 0.05},
        {"cve_id": "CVE-C", "severity": 2, "cvss": 7.0, "epss_probability": 0.7},
    ]
    snapshots._snapshots[snapshots.CVE_FACTS] = snapshots.Snapshot(1000, snapshots._freeze(rows))
    load_scores = AsyncMock(return_value={"CVE-A": Score(severity=4, cvss=9.0, epss=0.8)})
    monkeypatch.setattr(snapshots, "effective_cve_scores", load_scores)
    first = await snapshots.get_cached_cves(8, 0.5, set())
    assert [row["cve_id"] for row in first] == ["CVE-A"]
    first[0]["severity"] = 0
    second = await snapshots.get_cached_cves(8, 0.5, {"CVE-B"})
    assert [(row["cve_id"], row["severity"]) for row in second] == [("CVE-A", 4), ("CVE-B", 3)]
    load_scores.return_value = {}
    assert await snapshots.get_cached_cves(8, 0.5, set()) == []
    snapshot_state.now = 1300
    assert await snapshots.get_cached_cves(8, 0.5, set()) is None


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({}, False),
        ({"sec-fetch-site": "cross-site", "sec-fetch-mode": "cors", "sec-fetch-dest": "empty"}, False),
        ({"sec-fetch-site": "same-origin", "sec-fetch-mode": "navigate", "sec-fetch-dest": "document"}, False),
        ({"sec-fetch-site": "same-origin", "sec-fetch-mode": "cors", "sec-fetch-dest": "empty"}, True),
    ],
)
def test_ui_request_requires_same_origin_browser_fetch(headers, expected):
    request = Request({"type": "http", "headers": [(key.encode(), value.encode()) for key, value in headers.items()]})
    assert is_ui_request(request) is expected
