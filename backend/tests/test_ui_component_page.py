"""Component view (/cves/fixes): cached, live paged and legacy paths return the same pages."""

import time
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.schemas.cve import CveListItem, SeverityLevel
from app.services import fix_rollup_service
from app.stackrox import ui_snapshots


def _cve(cve_id: str, *, epss: float, cvss: float = 7.5, severity: int = 3, priority: bool = False) -> CveListItem:
    return CveListItem(
        cve_id=cve_id,
        severity=SeverityLevel(severity),
        cvss=cvss,
        epss_probability=epss,
        impact_score=5.0,
        fixable=True,
        fixed_by=None,
        affected_images=1,
        affected_deployments=1,
        first_seen=None,
        has_priority=priority,
    )


def _fact(name, version, system, cve_id, *, fixable, fixed=(), images=(), deployments=()):
    return {
        "component_name": name,
        "component_version": version,
        "operating_system": system,
        "cve_id": cve_id,
        "fixable": fixable,
        "fixed_by_versions": list(fixed),
        "image_pairs": [[image_id, f"quay.io/{image_id or 'unknown'}:1"] for image_id in images],
        "deployment_ids": list(deployments),
        "namespaces": ["east/payments"],
    }


# One row per (component group, CVE), the shape of the detail query and the legacy query.
FACTS = [
    _fact(
        "openssl",
        "1.0",
        "rhel:9",
        "CVE-1",
        fixable=True,
        fixed=["1.10", "1.9"],
        images=["a", "b"],
        deployments=["d1", "d2"],
    ),
    _fact("openssl", "1.0", "rhel:9", "CVE-2", fixable=False, images=["a"], deployments=["d1"]),
    _fact("openssl", "1.0", "debian:12", "CVE-1", fixable=True, fixed=["1.1"], images=["c"], deployments=["d3"]),
    _fact("zlib", "2.0", "rhel:9", "CVE-3", fixable=True, fixed=["2.1"], images=["", "c"], deployments=["d3"]),
    _fact("curl", "7.0", "", "CVE-4", fixable=False, images=["a", "d"], deployments=["d1", "d2", "d4"]),
    _fact("curl", "7.0", "", "CVE-3", fixable=True, fixed=["7.1"], images=["d"], deployments=["d4"]),
    _fact("glibc", "2.3", "rhel:9", "CVE-5", fixable=False, images=["e"], deployments=["d5"]),
    _fact("libhidden", "1.0", "", "CVE-HIDDEN", fixable=True, fixed=["1.1"], images=["f"], deployments=["d6"]),
]

VISIBLE = [
    _cve("CVE-1", epss=0.5),
    _cve("CVE-2", epss=0.5, cvss=9.0, severity=4),
    _cve("CVE-3", epss=0.5),
    _cve("CVE-4", epss=0.9),
    _cve("CVE-5", epss=0.1, priority=True),
    _cve("CVE-UNMAPPED", epss=0.2),
]


def _key(row) -> tuple[str, str, str]:
    return row["component_name"], row["component_version"], row["operating_system"]


def _summary_rows(facts, cve_ids):
    rows = [
        {
            **{k: f[k] for k in ("component_name", "component_version", "operating_system", "cve_id")},
            "fixable": f["fixable"],
        }
        for f in facts
        if cve_ids is None or f["cve_id"] in cve_ids
    ]
    return sorted(rows, key=lambda r: (*_key(r), r["cve_id"]))


class FakeStackRox:
    """In-memory stand-in for get_component_page_facts and get_component_cve_rows over FACTS."""

    def __init__(self, facts):
        self.facts = facts
        self.calls: list[str] = []

    async def page_facts(self, session, cve_ids, namespaces, *, group_keys=None, count_locations=False, **scope):
        if cve_ids == [] or namespaces == [] or group_keys == []:
            return []
        rows = sorted(
            (f for f in self.facts if cve_ids is None or f["cve_id"] in cve_ids),
            key=lambda r: (*_key(r), r["cve_id"]),
        )
        if group_keys is not None:
            self.calls.append("details")
            return [dict(f) for f in rows if _key(f) in set(group_keys)]
        if count_locations:
            self.calls.append("counts")
            groups: dict[tuple[str, str, str], tuple[set, set]] = {}
            for f in rows:
                images, deployments = groups.setdefault(_key(f), (set(), set()))
                images.update(image_id for image_id, _ in f["image_pairs"] if image_id)
                deployments.update(f["deployment_ids"])
            return [
                dict(zip(("component_name", "component_version", "operating_system"), key, strict=True))
                | {"affected_images": len(images), "affected_deployments": len(deployments)}
                for key, (images, deployments) in groups.items()
            ]
        self.calls.append("summary")
        return _summary_rows(rows, cve_ids)

    async def legacy_rows(self, session, cve_ids, namespaces, **scope):
        self.calls.append("legacy")
        rows = [dict(f) for f in self.facts if f["cve_id"] in cve_ids]
        return sorted(rows, key=lambda r: (*_key(r), r["cve_id"]))


@pytest.fixture
def stackrox(monkeypatch):
    fake = FakeStackRox(FACTS)
    monkeypatch.setattr(fix_rollup_service, "get_component_page_facts", fake.page_facts)
    monkeypatch.setattr(fix_rollup_service.sx, "get_component_cve_rows", fake.legacy_rows)
    monkeypatch.setattr(
        fix_rollup_service.sx,
        "list_namespaces",
        AsyncMock(return_value=[{"namespace": "payments", "cluster_name": "east"}]),
    )
    fetch = AsyncMock(return_value=list(VISIBLE))
    monkeypatch.setattr(fix_rollup_service, "fetch_filtered_cves", fetch)
    monkeypatch.delitem(ui_snapshots._snapshots, ui_snapshots.COMPONENTS, raising=False)
    fake.fetch = fetch
    return fake


def _set_snapshot(monkeypatch, facts, snapshot_type=ui_snapshots.Snapshot):
    rows = ui_snapshots._freeze(_summary_rows(facts, None))
    monkeypatch.setitem(ui_snapshots._snapshots, ui_snapshots.COMPONENTS, snapshot_type(time.monotonic(), rows))


def _sec_user():
    return MagicMock(id=1, can_see_all_namespaces=True, namespaces=[])


async def _page(
    user, *, page=1, page_size=50, sort_by="fixable_cves", sort_desc=True, fixable_only=False, ui=True, **filters
):
    return await fix_rollup_service.build_fix_rollup(
        user,
        object(),
        object(),
        page=page,
        page_size=page_size,
        sort_by=sort_by,
        sort_desc=sort_desc,
        image_id=None,
        fixable_only=fixable_only,
        use_ui_snapshot=ui,
        filters={"include_kev": True, "cluster": None, "namespace": None, "search": None, **filters},
    )


async def _all_pages(page_size, **kwargs):
    pages = [await _page(_sec_user(), page=page, page_size=page_size, **kwargs) for page in range(1, 9)]
    items = [item.model_dump() for response in pages for item in response.items]
    return items, {(p.total, p.visible_cves, p.unmapped_cves) for p in pages}


@pytest.mark.asyncio
@pytest.mark.parametrize("sort_by", [*fix_rollup_service.SORT_KEYS, "unknown"])
@pytest.mark.parametrize("sort_desc", [True, False])
@pytest.mark.parametrize("fixable_only", [False, True])
@pytest.mark.parametrize("page_size", [1, 2, 50])
async def test_cached_live_and_legacy_pages_are_identical(
    monkeypatch, stackrox, sort_by, sort_desc, fixable_only, page_size
):
    options = dict(sort_by=sort_by, sort_desc=sort_desc, fixable_only=fixable_only)
    legacy = await _all_pages(page_size, ui=False, **options)
    live = await _all_pages(page_size, **options)
    _set_snapshot(monkeypatch, FACTS)
    stackrox.calls.clear()
    cached = await _all_pages(page_size, **options)

    assert live == legacy
    assert cached == legacy
    expected_total = 4 if fixable_only else 5
    assert legacy[1] == {(expected_total, len(VISIBLE), 1)}
    assert len(legacy[0]) == expected_total
    # Only unfiltered reads may serve group summaries from the snapshot.
    assert ("summary" in stackrox.calls) is fixable_only
    assert "legacy" not in stackrox.calls


@pytest.mark.asyncio
async def test_prioritized_group_leads_and_details_merge_by_exact_group(stackrox):
    response = await _page(_sec_user(), sort_by="max_cvss")
    keys = [(i.component_name, i.operating_system, i.total_cves, i.fixable_cves) for i in response.items]
    assert keys[0] == ("glibc", "rhel:9", 1, 0)
    assert ("openssl", "rhel:9", 2, 1) in keys
    assert ("openssl", "debian:12", 1, 1) in keys
    zlib = next(i for i in response.items if i.component_name == "zlib")
    assert (zlib.affected_images, zlib.affected_deployments) == (1, 1)


@pytest.mark.asyncio
async def test_stale_snapshot_page_is_rebuilt_from_live_rows(monkeypatch, stackrox):
    live = (await _page(_sec_user(), page_size=2)).model_dump()
    # curl ranks on page 1 live; without CVE-4 its snapshot counts no longer match.
    stale = [f for f in FACTS if f["cve_id"] != "CVE-4"]
    _set_snapshot(monkeypatch, stale)
    stackrox.calls.clear()

    assert (await _page(_sec_user(), page_size=2)).model_dump() == live
    assert stackrox.calls.count("summary") == 1


@pytest.mark.asyncio
async def test_snapshot_expiring_during_the_request_is_not_served(monkeypatch, stackrox):
    class ExpiredAfterRead(ui_snapshots.Snapshot):
        @property
        def is_fresh(self) -> bool:
            return False

    live = (await _page(_sec_user())).model_dump()
    _set_snapshot(monkeypatch, FACTS, ExpiredAfterRead)
    stackrox.calls.clear()

    assert (await _page(_sec_user())).model_dump() == live
    assert stackrox.calls.count("summary") == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("user", "options", "cached"),
    [
        (_sec_user(), {}, True),
        (_sec_user(), {"ui": False}, False),
        (_sec_user(), {"cluster": "east"}, False),
        (_sec_user(), {"search": "CVE-1"}, False),
        (_sec_user(), {"ignore_thresholds": True}, False),
        (_sec_user(), {"fixable_only": True}, False),
        (MagicMock(id=2, can_see_all_namespaces=False, namespaces=[("payments", "east")]), {}, False),
    ],
)
async def test_snapshot_serves_only_unfiltered_organization_wide_ui_reads(monkeypatch, stackrox, user, options, cached):
    _set_snapshot(monkeypatch, FACTS)

    await _page(user, **options)

    assert ("summary" not in stackrox.calls and "legacy" not in stackrox.calls) is cached
    assert ("use_ui_snapshot" in stackrox.fetch.await_args.kwargs) is cached
