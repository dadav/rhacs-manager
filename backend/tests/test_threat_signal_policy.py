"""Threat-signal policy: explicit opt-in, labels, filters and the isolation boundary.

Rules under test (CLAUDE.md, ADR 0011):
- ``include_kev=False`` (the default) never touches the signal cache.
- Threat signals only label CVEs; KEV never bypasses the CVSS/EPSS floor.
- ``kev_only`` / ``ransomware_only`` are AND filters; unknown never matches.
- Explicit ``cvss_min`` / ``epss_min`` still apply to KEV CVEs.
- One snapshot per request, even if the cache refreshes mid-request.
- Digests, escalation preview, badges, alerts and every scheduled job never read signals.
"""

import inspect
import time
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

import app.services.cve_filter_service as svc
from app.i18n import ApiError
from app.models.cve_priority import CvePriority
from app.models.global_settings import GlobalSettings
from app.models.suppression_rule import SuppressionRule, SuppressionStatus, SuppressionType
from app.routers import dashboard as dashboard_router
from app.schemas.cve import CveListItem, SeverityLevel
from app.stackrox import threat_signals

from .conftest import make_current_user

PAYMENTS = ("payments", "cluster-a")
OTHER = ("other", "cluster-b")
SETTINGS = SimpleNamespace(min_cvss_score=7.0, min_epss_score=0.1, fix_overdue_threshold_days=30)

# StackRox rows: (cve_id, cvss, epss, namespace pair)
ROWS = [
    ("CVE-KEV-LOW", 3.0, 0.01, PAYMENTS),  # below the floor, CISA KEV
    ("CVE-PLAIN-LOW", 3.0, 0.01, PAYMENTS),  # below the floor, not flagged
    ("CVE-RANSOM", 9.0, 0.5, PAYMENTS),  # above the floor, KEV + ransomware
    ("CVE-UNKNOWN", 9.5, 0.6, PAYMENTS),  # above the floor, no signal data
    ("CVE-NOT", 8.0, 0.4, PAYMENTS),  # above the floor, explicitly not flagged
    ("CVE-KEV-ELSEWHERE", 9.8, 0.9, OTHER),  # KEV, but only in another team's namespace
]
SIGNALS = [
    {"cve_id": "CVE-KEV-LOW", "is_kev": True, "known_ransomware_campaign": None},
    {"cve_id": "CVE-RANSOM", "is_kev": True, "known_ransomware_campaign": True},
    {"cve_id": "CVE-NOT", "is_kev": False, "known_ransomware_campaign": False},
    {"cve_id": "CVE-KEV-ELSEWHERE", "is_kev": True, "known_ransomware_campaign": True},
]


def _row(cve_id: str, cvss: float, epss: float) -> dict:
    return {
        "cve_id": cve_id,
        "severity": 3,
        "cvss": cvss,
        "epss_probability": epss,
        "impact_score": 0.0,
        "fixable": False,
        "fixed_by": None,
        "affected_images": 1,
        "affected_deployments": 1,
        "first_seen": None,
    }


def _app_db(*, settings=SETTINGS, suppression_rules=()) -> AsyncMock:
    """App DB answering by queried entity; everything else is empty."""

    async def execute(statement):
        result = MagicMock()
        result.scalar_one_or_none.return_value = None
        result.scalars.return_value.all.return_value = []
        result.all.return_value = []
        result.__iter__ = lambda self: iter([])
        descriptions = getattr(statement, "column_descriptions", None) or [{}]
        entity = descriptions[0].get("entity")
        if entity is GlobalSettings:
            result.scalar_one_or_none.return_value = settings
        elif entity is SuppressionRule:
            result.scalars.return_value.all.return_value = list(suppression_rules)
        return result

    db = AsyncMock()
    db.execute.side_effect = execute
    return db


@pytest.fixture
def stackrox(monkeypatch):
    """Scoped StackRox stub that applies the floor with the always-show bypass like the SQL."""
    calls: dict = {}

    def visible(pairs, min_cvss, min_epss, always_show):
        return [
            _row(cve_id, cvss, epss)
            for cve_id, cvss, epss, pair in ROWS
            if pair in pairs and ((cvss >= min_cvss and epss >= min_epss) or cve_id in always_show)
        ]

    async def get_cves_for_namespaces(_sx, namespaces, min_cvss, min_epss, always_show):
        calls["always_show"] = set(always_show)
        return visible(set(namespaces), min_cvss, min_epss, set(always_show))

    async def get_all_cves(_sx, min_cvss, min_epss, always_show):
        calls["always_show"] = set(always_show)
        return visible({PAYMENTS, OTHER}, min_cvss, min_epss, set(always_show))

    async def list_namespaces(_sx):
        return [{"namespace": ns, "cluster_name": cl} for ns, cl in (PAYMENTS, OTHER)]

    async def empty_map(*_args, **_kwargs):
        return {}

    monkeypatch.setattr(svc.sx, "get_cves_for_namespaces", get_cves_for_namespaces)
    monkeypatch.setattr(svc.sx, "get_all_cves", get_all_cves)
    monkeypatch.setattr(svc.sx, "list_namespaces", list_namespaces)
    monkeypatch.setattr(svc.sx, "get_cve_component_map", empty_map)
    monkeypatch.setattr(svc.sx, "get_cve_namespace_cluster_map", empty_map)
    return calls


@pytest.fixture
def signals():
    return threat_signals.set_threat_signals(SIGNALS)


@pytest.fixture
def forbid_signal_reads(monkeypatch):
    """Any read of the signal cache fails the test."""

    async def forbidden():
        raise AssertionError("signal cache must not be read on this path")

    monkeypatch.setattr(svc, "get_threat_signals", forbidden)
    monkeypatch.setattr(threat_signals, "get_threat_signals", forbidden)


def _unavailable() -> None:
    threat_signals.reset_threat_signals()
    threat_signals._last_failed_at = time.monotonic()


TEAM = make_current_user(namespaces=[PAYMENTS])


async def _fetch(**kwargs) -> list[CveListItem]:
    return await svc.fetch_filtered_cves(TEAM, _app_db(), AsyncMock(), **kwargs)


def _ids(items: list[CveListItem]) -> set[str]:
    return {i.cve_id for i in items}


# --- default: old policy, cache untouched --------------------------------------------


async def test_default_never_reads_the_cache_and_keeps_old_floor(stackrox, signals, forbid_signal_reads):
    items = await _fetch()

    assert _ids(items) == {"CVE-RANSOM", "CVE-UNKNOWN", "CVE-NOT"}
    assert "CVE-KEV-LOW" not in stackrox["always_show"]
    assert all(i.is_kev is None and i.known_ransomware_campaign is None for i in items)


async def test_default_works_while_signals_are_unavailable(stackrox):
    _unavailable()
    assert _ids(await _fetch()) == {"CVE-RANSOM", "CVE-UNKNOWN", "CVE-NOT"}


@pytest.mark.parametrize("kwargs", [{"kev_only": True}, {"ransomware_only": True}])
async def test_signal_filters_without_opt_in_are_a_programming_error(stackrox, kwargs):
    with pytest.raises(ValueError):
        await _fetch(**kwargs)


# --- opt-in ------------------------------------------------------------------------


async def test_opt_in_labels_but_kev_never_bypasses_floor(stackrox, signals):
    items = {i.cve_id: i for i in await _fetch(include_kev=True)}

    # Same membership as without the opt-in: KEV below the floor stays hidden.
    assert set(items) == {"CVE-RANSOM", "CVE-UNKNOWN", "CVE-NOT"}
    assert "CVE-KEV-LOW" not in stackrox["always_show"]
    assert (items["CVE-RANSOM"].is_kev, items["CVE-RANSOM"].known_ransomware_campaign) == (True, True)
    assert (items["CVE-NOT"].is_kev, items["CVE-NOT"].known_ransomware_campaign) == (False, False)
    assert (items["CVE-UNKNOWN"].is_kev, items["CVE-UNKNOWN"].known_ransomware_campaign) == (None, None)


async def test_kev_never_widens_namespace_visibility(stackrox, signals):
    items = await _fetch(include_kev=True)

    assert "CVE-KEV-ELSEWHERE" not in _ids(items)
    assert "CVE-KEV-ELSEWHERE" not in stackrox["always_show"]


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"kev_only": True}, {"CVE-RANSOM"}),
        ({"ransomware_only": True}, {"CVE-RANSOM"}),
        ({"kev_only": True, "ransomware_only": True}, {"CVE-RANSOM"}),
        ({"kev_only": True, "search": "PLAIN"}, set()),
    ],
)
async def test_signal_filters_are_conjunctive_and_unknown_never_matches(stackrox, signals, kwargs, expected):
    assert _ids(await _fetch(include_kev=True, **kwargs)) == expected


async def test_explicit_score_filters_still_apply_to_kev(stackrox, signals):
    assert _ids(await _fetch(include_kev=True, kev_only=True, cvss_min=5.0)) == {"CVE-RANSOM"}
    assert _ids(await _fetch(include_kev=True, kev_only=True, epss_min=0.2)) == {"CVE-RANSOM"}


async def test_suppression_still_hides_kev(stackrox, signals):
    rule = SimpleNamespace(
        type=SuppressionType.cve,
        status=SuppressionStatus.approved,
        cve_id="CVE-RANSOM",
        scope={"mode": "all", "targets": []},
        component_name=None,
        version_pattern=None,
    )
    items = await svc.fetch_filtered_cves(
        TEAM, _app_db(suppression_rules=[rule]), AsyncMock(), include_kev=True, kev_only=True
    )
    assert _ids(items) == set()


async def test_opt_in_without_signals_is_503(stackrox):
    _unavailable()
    with pytest.raises(ApiError) as exc:
        await _fetch(include_kev=True)
    assert exc.value.status_code == 503


async def test_one_snapshot_per_request_even_if_cache_refreshes(stackrox, signals, monkeypatch):
    original = svc.sx.get_cves_for_namespaces

    async def refresh_mid_request(*args):
        # A refresh lands while the request runs: KEV flags flip everywhere.
        threat_signals.set_threat_signals(
            [{"cve_id": row[0], "is_kev": False, "known_ransomware_campaign": False} for row in ROWS]
        )
        return await original(*args)

    monkeypatch.setattr(svc.sx, "get_cves_for_namespaces", refresh_mid_request)
    items = {i.cve_id: i for i in await _fetch(include_kev=True, kev_only=True)}

    # Filter and labels both come from the snapshot taken at the start.
    assert set(items) == {"CVE-RANSOM"}
    assert items["CVE-RANSOM"].known_ransomware_campaign is True


async def test_caller_snapshot_is_used_instead_of_the_cache(stackrox, signals, forbid_signal_reads):
    snapshot = threat_signals.build_threat_signals(
        [{"cve_id": "CVE-UNKNOWN", "is_kev": True, "known_ransomware_campaign": None}], loaded_at=0
    )
    items = await _fetch(include_kev=True, kev_only=True, threat_signals=snapshot)
    assert _ids(items) == {"CVE-UNKNOWN"}


async def test_prioritized_cves_stay_first_with_kev_filter(stackrox, signals, monkeypatch):
    async def execute(statement):
        result = MagicMock()
        result.scalar_one_or_none.return_value = None
        result.scalars.return_value.all.return_value = []
        result.all.return_value = []
        result.__iter__ = lambda self: iter([])
        entity = statement.column_descriptions[0].get("entity")
        if entity is GlobalSettings:
            result.scalar_one_or_none.return_value = SETTINGS
        elif entity is CvePriority:
            result.scalars.return_value.all.return_value = [
                SimpleNamespace(cve_id="CVE-KEV-LOW", priority=SimpleNamespace(value="high"), deadline=None)
            ]
        return result

    db = AsyncMock()
    db.execute.side_effect = execute
    items = await svc.fetch_filtered_cves(TEAM, db, AsyncMock(), include_kev=True, kev_only=True, sort_by="cvss")
    assert [i.cve_id for i in items] == ["CVE-KEV-LOW", "CVE-RANSOM"]


# --- routes opt in and forward the filters -------------------------------------------


@pytest.fixture
def patched_fetch(monkeypatch):
    item = CveListItem(
        cve_id="CVE-RANSOM",
        severity=SeverityLevel.CRITICAL,
        cvss=9.0,
        epss_probability=0.5,
        impact_score=0.0,
        fixable=True,
        fixed_by=None,
        affected_images=1,
        affected_deployments=1,
        first_seen=None,
        is_kev=True,
        known_ransomware_campaign=True,
    )
    items = [item, item.model_copy(update={"cve_id": "CVE-2"})]
    fetch = AsyncMock(return_value=svc._FilteredCves(items=items, scope_pairs=[], component_names_loaded=True))
    monkeypatch.setattr(svc, "_filter_cves", fetch)
    monkeypatch.setattr(svc, "_apply_responsibility_labels", AsyncMock())
    return fetch


async def test_cve_list_opts_in_and_paginates_filtered_items(team_member_client: httpx.AsyncClient, patched_fetch):
    resp = await team_member_client.get(
        "/api/cves", params={"kev_only": "true", "ransomware_only": "true", "page": 2, "page_size": 1}
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 2 and [i["cve_id"] for i in body["items"]] == ["CVE-2"]
    assert body["items"][0]["is_kev"] is True and body["items"][0]["known_ransomware_campaign"] is True
    kwargs = patched_fetch.call_args.kwargs
    assert (kwargs["include_kev"], kwargs["kev_only"], kwargs["ransomware_only"]) == (True, True, True)


async def test_fix_rollup_opts_in_and_forwards_filters(team_member_client: httpx.AsyncClient, monkeypatch):
    from app.routers import cves as cves_router

    build = AsyncMock(
        return_value={"items": [], "total": 0, "page": 1, "page_size": 50, "visible_cves": 0, "unmapped_cves": 0}
    )
    monkeypatch.setattr(cves_router, "build_fix_rollup", build)

    resp = await team_member_client.get("/api/cves/fixes", params={"kev_only": "true"})

    assert resp.status_code == 200
    filters = build.call_args.kwargs["filters"]
    assert (filters["include_kev"], filters["kev_only"], filters["ransomware_only"]) == (True, True, False)


async def test_fix_rollup_nested_cves_carry_flags():
    from app.services.fix_rollup_service import aggregate_component_rows

    item = CveListItem(
        cve_id="CVE-RANSOM",
        severity=SeverityLevel.CRITICAL,
        cvss=9.0,
        epss_probability=0.5,
        impact_score=0.0,
        fixable=True,
        fixed_by=None,
        affected_images=1,
        affected_deployments=1,
        first_seen=None,
        is_kev=True,
        known_ransomware_campaign=None,
    )
    rows = [
        {
            "cve_id": "CVE-RANSOM",
            "component_name": "openssl",
            "component_version": "1.0",
            "operating_system": "rhel:9",
            "fixed_by_versions": ["1.1"],
            "fixable": True,
            "image_pairs": [["img", "registry/app"]],
            "deployment_ids": ["d1"],
            "namespaces": ["payments"],
        }
    ]
    [component] = aggregate_component_rows(rows, {"CVE-RANSOM": item})
    assert (component.cves[0].is_kev, component.cves[0].known_ransomware_campaign) == (True, None)


async def test_exports_opt_in_and_carry_flags(team_member_client: httpx.AsyncClient, monkeypatch):
    from app.routers import exports as exports_router

    captured: dict = {}

    async def load_export_rows(_user, _app_db, _sx_db, *, export_format, **filters):
        captured.update(filters)
        return []

    monkeypatch.setattr(exports_router, "load_export_rows", load_export_rows)
    resp = await team_member_client.get("/api/exports/excel", params={"ransomware_only": "true"})

    assert resp.status_code == 200
    assert (captured["include_kev"], captured["kev_only"], captured["ransomware_only"]) == (True, False, True)


async def test_export_rows_include_flags(stackrox, signals, monkeypatch):
    from app.services import cve_export_service

    async def no_details(*_args, **_kwargs):
        return {}

    monkeypatch.setattr(cve_export_service.sx, "get_export_deployments", no_details)
    monkeypatch.setattr(cve_export_service.sx, "get_export_components", no_details)
    rows = await cve_export_service.load_export_rows(
        TEAM, _app_db(), AsyncMock(), export_format="excel", include_kev=True, kev_only=True
    )
    assert {(r["cve_id"], r["is_kev"], r["known_ransomware_campaign"]) for r in rows} == {
        ("CVE-RANSOM", True, True),
    }


@pytest.mark.parametrize("lang", ["de", "en"])
@pytest.mark.parametrize("flags", [(True, None), (False, True), (None, None)])
def test_pdf_renders_signal_rows_and_filter_labels(lang, flags):
    from app.exports.pdf_generator import TRANSLATIONS, generate_cve_pdf

    row = {
        "cve_id": "CVE-1",
        "severity": 4,
        "cvss": 9.0,
        "epss_probability": 0.5,
        "fixable": True,
        "fixed_by": None,
        "first_seen": None,
        "published_on": None,
        "is_kev": flags[0],
        "known_ransomware_campaign": flags[1],
        "components": [],
        "deployments": [],
    }
    pdf = generate_cve_pdf([row], metadata={"filters": {"kev_only": True, "ransomware_only": True}}, lang=lang)
    assert pdf.startswith(b"%PDF")
    assert set(TRANSLATIONS[lang]["signal_labels"]) == {True, False, None}


async def test_cve_detail_503_comes_after_access_checks(team_member_client: httpx.AsyncClient, monkeypatch):
    from app.routers import cves as cves_router

    _unavailable()
    monkeypatch.setattr(cves_router.sx, "get_cve_detail", AsyncMock(return_value=None))
    monkeypatch.setattr(cves_router, "has_visible_remediation", AsyncMock(return_value=False))

    # Not visible: still a plain 404, the signal outage is not revealed first.
    assert (await team_member_client.get("/api/cves/CVE-HIDDEN")).status_code == 404


# --- dashboard ---------------------------------------------------------------------


def _item(cve_id, *, prio=False, fixable=False, kev=None, ransomware=None, epss=0.1, severity=3) -> CveListItem:
    return CveListItem(
        cve_id=cve_id,
        severity=SeverityLevel(severity),
        cvss=5.0,
        epss_probability=epss,
        impact_score=0.0,
        fixable=fixable,
        fixed_by=None,
        affected_images=1,
        affected_deployments=1,
        first_seen=None,
        has_priority=prio,
        is_kev=kev,
        known_ransomware_campaign=ransomware,
    )


def test_fix_first_order_and_unknown_equals_not_flagged():
    items = [
        _item("CVE-E", epss=0.9),
        _item("CVE-CRIT-LOW-EPSS", severity=4, epss=0.001),
        _item("CVE-D-UNKNOWN", kev=None, epss=0.5),
        _item("CVE-C-FALSE", kev=False, epss=0.5),
        _item("CVE-B-KEV", kev=True, epss=0.01),
        _item("CVE-A-RANSOM", ransomware=True, epss=0.01),
        _item("CVE-FIX", fixable=True, epss=0.0),
        _item("CVE-PRIO", prio=True, epss=0.0),
    ]
    ranked = [i.cve_id for i in sorted(items, key=dashboard_router.fix_first_key)]
    assert ranked == [
        "CVE-PRIO",
        "CVE-FIX",
        "CVE-A-RANSOM",
        "CVE-B-KEV",
        # Severity ranks before EPSS.
        "CVE-CRIT-LOW-EPSS",
        "CVE-E",
        # False and unknown share one rank; the CVE id breaks the tie.
        "CVE-C-FALSE",
        "CVE-D-UNKNOWN",
    ]


def test_dashboard_counts_flags_only_true(signals):
    # Callers pass the current set (remediated CVEs already removed); unknown and
    # False never count.
    counts = dashboard_router.count_flagged(["CVE-KEV-LOW", "CVE-RANSOM", "CVE-UNKNOWN", "CVE-NOT"], signals)
    assert counts == (2, 1)
    assert dashboard_router.count_flagged(["CVE-KEV-LOW", "CVE-UNKNOWN", "CVE-NOT"], signals) == (1, 0)


# --- isolation: background consumers keep the old policy ------------------------------


async def test_team_digest_does_not_opt_in(monkeypatch, forbid_signal_reads):
    from app.services import team_notifications as team

    fetch = AsyncMock(return_value=[])
    monkeypatch.setattr(team, "fetch_filtered_cves", fetch)
    monkeypatch.setattr(team.sx, "get_component_cve_rows", AsyncMock(return_value=[]))
    monkeypatch.setattr(team, "_remediation_counts", AsyncMock(return_value={}))
    monkeypatch.setattr(team, "_expiring_ra_count", AsyncMock(return_value=0))
    monkeypatch.setattr(team, "TeamDigestStats", lambda **kwargs: kwargs)
    recipient = SimpleNamespace(
        as_current_user=lambda: TEAM, namespaces=[PAYMENTS], user=SimpleNamespace(has_all_namespaces=False)
    )
    monkeypatch.setattr(team, "_visibility_key", lambda _r: "k")

    await team.build_team_digest_stats(AsyncMock(), AsyncMock(), recipient, datetime(2026, 11, 30), {})

    assert fetch.call_args.kwargs.get("include_kev", False) is False


async def test_escalation_preview_ignores_kev(monkeypatch, signals, forbid_signal_reads):
    from app.services import escalation_preview

    captured: dict = {}

    async def get_cve_escalation_inputs(_sx, _ns, _min_cvss, _min_epss, always_show):
        captured["always_show"] = set(always_show)
        return []

    monkeypatch.setattr(escalation_preview.sx, "get_cve_escalation_inputs", get_cve_escalation_inputs)
    settings = SimpleNamespace(
        escalation_rules=[{"severity_min": 0, "days_to_level1": 5}],
        escalation_warning_days=3,
        min_cvss_score=7.0,
        min_epss_score=0.1,
    )

    await escalation_preview.compute_upcoming_escalations(AsyncMock(), _app_db(), [PAYMENTS], settings)

    assert captured["always_show"].isdisjoint(signals.kev_cve_ids)


async def test_public_badge_ignores_kev(monkeypatch, signals, forbid_signal_reads):
    from app.models.badge import BadgeToken
    from app.routers import badges as badges_router

    badge = SimpleNamespace(
        is_sec_team=False, label="CVEs", namespace=None, cluster_name=None, scope_namespaces=None, token="kevtest"
    )

    async def execute(statement):
        result = MagicMock()
        result.scalar_one_or_none.return_value = None
        result.__iter__ = lambda self: iter([])
        entity = statement.column_descriptions[0].get("entity")
        if entity is BadgeToken:
            result.scalar_one_or_none.return_value = badge
        elif entity is GlobalSettings:
            result.scalar_one_or_none.return_value = SETTINGS
        return result

    captured: dict = {}

    async def get_all_cves(_sx, _min_cvss, _min_epss, always_show):
        captured["always_show"] = set(always_show)
        return []

    db = AsyncMock()
    db.execute.side_effect = execute
    monkeypatch.setattr(badges_router.sx, "get_all_cves", get_all_cves)
    badges_router._svg_cache.pop("kevtest", None)

    await badges_router.get_badge_svg("kevtest", app_db=db, sx_db=AsyncMock())

    assert captured["always_show"].isdisjoint(signals.kev_cve_ids)
    badges_router._svg_cache.pop("kevtest", None)


@pytest.mark.parametrize(
    "module_name",
    [
        "app.services.team_notifications",
        "app.services.escalation_preview",
        "app.services.escalation_rules",
        "app.services.escalation_workspace",
        "app.services.cve_subscription_service",
        "app.services.notification_summary_service",
        "app.notifications.service",
        "app.mail.service",
        "app.routers.badges",
        "app.stackrox.queries.alerts",
    ],
)
def test_automation_modules_never_reference_threat_signals(module_name):
    import importlib

    source = inspect.getsource(importlib.import_module(module_name))
    assert "threat_signal" not in source
    assert "include_kev" not in source


def test_no_scheduled_job_reads_threat_signals():
    from app.tasks import scheduler

    source = inspect.getsource(scheduler)
    assert "threat_signal" not in source
    assert "include_kev" not in source
