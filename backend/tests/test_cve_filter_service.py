"""Unit tests for pure functions in app.services.cve_filter_service."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest

from app.models.remediation import RemediationStatus
from app.models.suppression_rule import SuppressionStatus, SuppressionType
from app.schemas.cve import SeverityLevel
from app.services.cve_filter_service import (
    _build_cve_item,
    _compute_suppressed_cves,
    _is_cve_suppressed_by_rules,
    _matches_component_rule,
    compute_per_rule_matched_counts,
    compute_remediation_status,
)


def _make_rule(
    *,
    type: SuppressionType = SuppressionType.cve,
    status: SuppressionStatus = SuppressionStatus.approved,
    cve_id: str | None = None,
    component_name: str | None = None,
    version_pattern: str | None = None,
    scope: dict | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(),
        type=type,
        status=status,
        cve_id=cve_id,
        component_name=component_name,
        version_pattern=version_pattern,
        scope=scope,
    )


# --- _matches_component_rule ---


class TestMatchesComponentRule:
    def test_exact_name_any_version(self):
        rule = _make_rule(
            type=SuppressionType.component,
            component_name="openssl",
            version_pattern=None,
        )
        assert _matches_component_rule(rule, [("openssl", "1.1.1")]) is True

    def test_wildcard_version(self):
        rule = _make_rule(
            type=SuppressionType.component,
            component_name="openssl",
            version_pattern="1.1.*",
        )
        assert _matches_component_rule(rule, [("openssl", "1.1.3")]) is True

    def test_wrong_name(self):
        rule = _make_rule(
            type=SuppressionType.component,
            component_name="openssl",
            version_pattern=None,
        )
        assert _matches_component_rule(rule, [("libcurl", "7.0")]) is False

    def test_version_mismatch(self):
        rule = _make_rule(
            type=SuppressionType.component,
            component_name="openssl",
            version_pattern="3.*",
        )
        assert _matches_component_rule(rule, [("openssl", "1.1.1")]) is False

    def test_empty_components(self):
        rule = _make_rule(
            type=SuppressionType.component,
            component_name="openssl",
            version_pattern=None,
        )
        assert _matches_component_rule(rule, []) is False


# --- _is_cve_suppressed_by_rules ---


class TestIsCveSuppressedByRules:
    def test_global_scope_suppresses(self):
        rule = _make_rule(
            cve_id="CVE-2024-0001",
            scope={"mode": "all", "targets": []},
        )
        result = _is_cve_suppressed_by_rules("CVE-2024-0001", [rule], {}, None)
        assert result is True

    def test_namespace_full_coverage(self):
        rule = _make_rule(
            cve_id="CVE-2024-0001",
            scope={
                "mode": "namespace",
                "targets": [
                    {"cluster_name": "c1", "namespace": "ns1"},
                    {"cluster_name": "c1", "namespace": "ns2"},
                ],
            },
        )
        ns_map = {"CVE-2024-0001": {("c1", "ns1"), ("c1", "ns2")}}
        result = _is_cve_suppressed_by_rules("CVE-2024-0001", [rule], ns_map, None)
        assert result is True

    def test_namespace_partial_coverage(self):
        rule = _make_rule(
            cve_id="CVE-2024-0001",
            scope={
                "mode": "namespace",
                "targets": [{"cluster_name": "c1", "namespace": "ns1"}],
            },
        )
        ns_map = {"CVE-2024-0001": {("c1", "ns1"), ("c1", "ns2")}}
        result = _is_cve_suppressed_by_rules("CVE-2024-0001", [rule], ns_map, None)
        assert result is False

    def test_no_matching_rules(self):
        rule = _make_rule(cve_id="CVE-2024-9999", scope={"mode": "all", "targets": []})
        result = _is_cve_suppressed_by_rules("CVE-2024-0001", [rule], {}, None)
        assert result is False

    def test_empty_locations(self):
        rule = _make_rule(
            cve_id="CVE-2024-0001",
            scope={
                "mode": "namespace",
                "targets": [{"cluster_name": "c1", "namespace": "ns1"}],
            },
        )
        ns_map: dict = {"CVE-2024-0001": set()}
        result = _is_cve_suppressed_by_rules("CVE-2024-0001", [rule], ns_map, None)
        assert result is False

    def test_user_namespace_narrowing(self):
        """Rule covers ns1 and ns2, but user only sees ns1 → suppressed."""
        rule = _make_rule(
            cve_id="CVE-2024-0001",
            scope={
                "mode": "namespace",
                "targets": [{"cluster_name": "c1", "namespace": "ns1"}],
            },
        )
        ns_map = {"CVE-2024-0001": {("c1", "ns1"), ("c1", "ns2")}}
        user_ns = {("c1", "ns1")}
        result = _is_cve_suppressed_by_rules("CVE-2024-0001", [rule], ns_map, user_ns)
        assert result is True


# --- _compute_suppressed_cves ---


class TestComputeSuppressedCves:
    def test_cve_rule_global(self):
        rule = _make_rule(
            cve_id="CVE-2024-0001",
            scope={"mode": "all", "targets": []},
        )
        result = _compute_suppressed_cves(
            cve_rules=[rule],
            component_rules=[],
            component_version_map={},
            all_cve_ids=["CVE-2024-0001", "CVE-2024-0002"],
            cve_namespace_map={},
        )
        assert result == {"CVE-2024-0001"}

    def test_component_rule_suppression(self):
        comp_rule = _make_rule(
            type=SuppressionType.component,
            component_name="openssl",
            version_pattern=None,
        )
        result = _compute_suppressed_cves(
            cve_rules=[],
            component_rules=[comp_rule],
            component_version_map={"CVE-2024-0001": [("openssl", "1.1.1")]},
            all_cve_ids=["CVE-2024-0001"],
        )
        assert result == {"CVE-2024-0001"}

    def test_combined_cve_and_component(self):
        cve_rule = _make_rule(
            cve_id="CVE-2024-0001",
            scope={"mode": "all", "targets": []},
        )
        comp_rule = _make_rule(
            type=SuppressionType.component,
            component_name="libcurl",
            version_pattern=None,
        )
        result = _compute_suppressed_cves(
            cve_rules=[cve_rule],
            component_rules=[comp_rule],
            component_version_map={"CVE-2024-0002": [("libcurl", "7.8")]},
            all_cve_ids=["CVE-2024-0001", "CVE-2024-0002", "CVE-2024-0003"],
            cve_namespace_map={},
        )
        assert result == {"CVE-2024-0001", "CVE-2024-0002"}

    def test_no_namespace_map_fallback(self):
        """Without cve_namespace_map, CVE rules suppress by ID match alone."""
        rule = _make_rule(
            cve_id="CVE-2024-0001",
            scope={
                "mode": "namespace",
                "targets": [{"cluster_name": "c1", "namespace": "ns1"}],
            },
        )
        result = _compute_suppressed_cves(
            cve_rules=[rule],
            component_rules=[],
            component_version_map={},
            all_cve_ids=["CVE-2024-0001"],
            cve_namespace_map=None,
        )
        assert result == {"CVE-2024-0001"}

    def test_empty_rules(self):
        result = _compute_suppressed_cves(
            cve_rules=[],
            component_rules=[],
            component_version_map={},
            all_cve_ids=["CVE-2024-0001"],
        )
        assert result == set()


# --- compute_per_rule_matched_counts ---


class TestComputePerRuleMatchedCounts:
    def test_cve_rule_present(self):
        rule = _make_rule(cve_id="CVE-2024-0001")
        counts = compute_per_rule_matched_counts([rule], {"CVE-2024-0001", "CVE-2024-0002"}, {})
        assert counts[rule.id] == 1

    def test_cve_rule_absent(self):
        rule = _make_rule(cve_id="CVE-2024-9999")
        counts = compute_per_rule_matched_counts([rule], {"CVE-2024-0001"}, {})
        assert counts[rule.id] == 0

    def test_component_rule_multiple_matches(self):
        rule = _make_rule(
            type=SuppressionType.component,
            component_name="openssl",
            version_pattern=None,
        )
        comp_map = {
            "CVE-2024-0001": [("openssl", "1.1.1")],
            "CVE-2024-0002": [("openssl", "3.0.0")],
            "CVE-2024-0003": [("libcurl", "7.0")],
        }
        counts = compute_per_rule_matched_counts(
            [rule],
            {"CVE-2024-0001", "CVE-2024-0002", "CVE-2024-0003"},
            comp_map,
        )
        assert counts[rule.id] == 2

    def test_component_rule_zero_matches(self):
        rule = _make_rule(
            type=SuppressionType.component,
            component_name="zlib",
            version_pattern=None,
        )
        counts = compute_per_rule_matched_counts(
            [rule],
            {"CVE-2024-0001"},
            {"CVE-2024-0001": [("openssl", "1.1.1")]},
        )
        assert counts[rule.id] == 0


# --- _build_cve_item ---


class TestBuildCveItem:
    def _base_cve(self, **overrides) -> dict:
        defaults = {
            "cve_id": "CVE-2024-0001",
            "severity": 3,
            "cvss": 7.5,
            "epss_probability": 0.05,
            "impact_score": 6.0,
            "fixable": True,
            "fixed_by": "1.2.0",
            "affected_images": 2,
            "affected_deployments": 3,
            "first_seen": None,
            "published_on": None,
            "operating_system": "rhel:9",
        }
        defaults.update(overrides)
        return defaults

    def test_basic_construction(self):
        item = _build_cve_item(self._base_cve(), {}, {})
        assert item.cve_id == "CVE-2024-0001"
        assert item.severity == SeverityLevel.IMPORTANT
        assert item.has_priority is False
        assert item.has_risk_acceptance is False
        assert item.is_suppressed is False

    def test_with_priority(self):
        priority = SimpleNamespace(
            priority=SimpleNamespace(value="critical"),
            deadline=None,
        )
        item = _build_cve_item(self._base_cve(), {"CVE-2024-0001": priority}, {})
        assert item.has_priority is True
        assert item.priority_level == "critical"

    def test_with_risk_acceptance(self):
        acceptance = SimpleNamespace(
            id=uuid4(),
            status=SimpleNamespace(value="approved"),
        )
        item = _build_cve_item(self._base_cve(), {}, {"CVE-2024-0001": acceptance})
        assert item.has_risk_acceptance is True
        assert item.risk_acceptance_status == "approved"

    def test_suppressed_flag(self):
        item = _build_cve_item(
            self._base_cve(),
            {},
            {},
            suppressed_cve_ids={"CVE-2024-0001"},
        )
        assert item.is_suppressed is True

    def test_component_names_sorted(self):
        item = _build_cve_item(
            self._base_cve(),
            {},
            {},
            component_map={"CVE-2024-0001": ["zlib", "openssl", "openssl"]},
        )
        assert item.component_names == ["openssl", "zlib"]


# --- compute_remediation_status ---


def _rem(cve_id: str, cluster: str, namespace: str, status: RemediationStatus) -> SimpleNamespace:
    return SimpleNamespace(
        cve_id=cve_id, cluster_name=cluster, namespace=namespace, responsibility_key="namespace", status=status
    )


def _app_db_with(remediations: list) -> AsyncMock:
    """Mock AsyncSession whose execute(...).scalars().all() returns the remediations."""
    db = AsyncMock()
    result = SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: remediations))
    db.execute = AsyncMock(return_value=result)
    return db


async def _status(remediations: list, affected: dict[str, set[tuple[str, str]]], cve_ids: list[str]) -> dict[str, str]:
    app_db = _app_db_with(remediations)
    with patch(
        "app.services.cve_filter_service.sx.get_cve_namespace_cluster_map",
        AsyncMock(return_value=affected),
    ):
        return await compute_remediation_status(app_db, AsyncMock(), cve_ids, None)


class TestComputeRemediationStatus:
    async def test_empty_cve_ids_returns_empty(self):
        result = await compute_remediation_status(AsyncMock(), AsyncMock(), [], None)
        assert result == {}

    async def test_no_remediation_is_unremediated(self):
        result = await _status([], {"CVE-1": {("c1", "ns1")}}, ["CVE-1"])
        assert result == {"CVE-1": "unremediated"}

    async def test_open_remediation_is_in_progress(self):
        rems = [_rem("CVE-1", "c1", "ns1", RemediationStatus.open)]
        result = await _status(rems, {"CVE-1": {("c1", "ns1")}}, ["CVE-1"])
        assert result == {"CVE-1": "in_progress"}

    async def test_all_pairs_terminal_is_remediated(self):
        rems = [_rem("CVE-1", "c1", "ns1", RemediationStatus.resolved)]
        result = await _status(rems, {"CVE-1": {("c1", "ns1")}}, ["CVE-1"])
        assert result == {"CVE-1": "remediated"}

    async def test_wont_fix_counts_as_terminal(self):
        rems = [_rem("CVE-1", "c1", "ns1", RemediationStatus.wont_fix)]
        result = await _status(rems, {"CVE-1": {("c1", "ns1")}}, ["CVE-1"])
        assert result == {"CVE-1": "remediated"}

    async def test_partial_terminal_coverage_is_unremediated(self):
        # Two affected pairs, only one resolved.
        rems = [_rem("CVE-1", "c1", "ns1", RemediationStatus.resolved)]
        result = await _status(rems, {"CVE-1": {("c1", "ns1"), ("c1", "ns2")}}, ["CVE-1"])
        assert result == {"CVE-1": "unremediated"}

    async def test_remediation_for_unaffected_pair_is_unremediated(self):
        rems = [_rem("CVE-1", "c1", "nsX", RemediationStatus.resolved)]
        result = await _status(rems, {"CVE-1": {("c1", "ns1")}}, ["CVE-1"])
        assert result == {"CVE-1": "unremediated"}

    async def test_mixed_terminal_and_open_is_in_progress(self):
        rems = [
            _rem("CVE-1", "c1", "ns1", RemediationStatus.resolved),
            _rem("CVE-1", "c1", "ns2", RemediationStatus.open),
        ]
        result = await _status(rems, {"CVE-1": {("c1", "ns1"), ("c1", "ns2")}}, ["CVE-1"])
        assert result == {"CVE-1": "in_progress"}

    async def test_stackrox_map_only_for_cves_with_remediations(self):
        rems = [_rem("CVE-2", "c1", "ns1", RemediationStatus.open)]
        cve_map = AsyncMock(return_value={"CVE-2": {("c1", "ns1")}})
        with patch("app.services.cve_filter_service.sx.get_cve_namespace_cluster_map", cve_map):
            result = await compute_remediation_status(_app_db_with(rems), AsyncMock(), ["CVE-1", "CVE-2"], None)
        assert result == {"CVE-1": "unremediated", "CVE-2": "in_progress"}
        assert cve_map.await_args.args[1] == ["CVE-2"]

    async def test_no_remediations_skips_stackrox(self):
        cve_map = AsyncMock(return_value={})
        with patch("app.services.cve_filter_service.sx.get_cve_namespace_cluster_map", cve_map):
            result = await compute_remediation_status(_app_db_with([]), AsyncMock(), ["CVE-1"], None)
        assert result == {"CVE-1": "unremediated"}
        cve_map.assert_not_awaited()


@pytest.fixture
async def fixed_cve_context(monkeypatch):
    from app.services import cve_filter_service as svc

    from .conftest import make_current_user
    from .test_cve_access import remediation_store

    user = make_current_user(namespaces=[("payments", "cluster-a")])
    settings = SimpleNamespace(min_cvss_score=7.0, min_epss_score=0.5)
    monkeypatch.setattr(svc, "_get_settings", AsyncMock(return_value=settings))
    monkeypatch.setattr(svc, "compute_suppression_sets", AsyncMock(return_value=({"CVE-FIXED"}, set())))
    monkeypatch.setattr(svc, "subscribed_cve_ids", AsyncMock(return_value={"CVE-FIXED"}))
    sx = SimpleNamespace(
        get_cves_for_namespaces=AsyncMock(return_value=[]),
        get_cve_component_map=AsyncMock(return_value={}),
        get_cve_namespace_cluster_map=AsyncMock(return_value={}),
        get_cve_facts_bulk=AsyncMock(return_value={}),
    )
    monkeypatch.setattr(svc, "sx", sx)
    async with remediation_store() as real_db:

        async def execute(query):
            if "FROM remediations" in str(query):
                return await real_db.execute(query)
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))

        db = AsyncMock()
        db.execute.side_effect = execute
        yield svc, user, db, sx


async def test_fixed_rows_only_when_switch_is_on(fixed_cve_context):
    svc, user, db, sx = fixed_cve_context
    assert await svc.fetch_filtered_cves(user, db, AsyncMock()) == []
    sx.get_cve_facts_bulk.assert_not_awaited()
    items = await svc.fetch_filtered_cves(user, db, AsyncMock(), show_remediated=True)
    assert [i.cve_id for i in items] == ["CVE-FIXED"]
    item = items[0]
    assert item.no_longer_affected is True
    assert item.remediation_status == "remediated"
    assert (item.affected_images, item.affected_deployments, item.first_seen, item.fixable) == (0, 0, None, False)
    assert (item.severity, item.cvss, item.epss_probability) == (0, 0, 0)
    assert item.is_subscribed is True
    assert item.is_suppressed is False
    assert sx.get_cves_for_namespaces.await_args.args[2:4] == (7.0, 0.5)
    sx.get_cve_facts_bulk.assert_awaited_once()


async def test_still_reported_below_thresholds_is_not_fixed(fixed_cve_context):
    svc, user, db, sx = fixed_cve_context
    sx.get_cve_namespace_cluster_map.return_value = {"CVE-FIXED": {("cluster-a", "payments")}}
    assert await svc.fetch_filtered_cves(user, db, AsyncMock(), show_remediated=True) == []
    assert sx.get_cve_namespace_cluster_map.await_args.args[2] == [("payments", "cluster-a")]


@pytest.mark.parametrize("status", ["in_progress", "unremediated"])
async def test_nonterminal_filter_does_not_load_fixed_rows(fixed_cve_context, status):
    svc, user, db, sx = fixed_cve_context
    assert await svc.fetch_filtered_cves(user, db, AsyncMock(), show_remediated=True, remediation_status=status) == []
    sx.get_cve_facts_bulk.assert_not_awaited()


@pytest.mark.parametrize("cve_id", ["CVE-WONT", "CVE-FOREIGN", "CVE-OPEN"])
async def test_wont_fix_open_and_foreign_remediations_are_not_listed(fixed_cve_context, cve_id):
    svc, user, db, _ = fixed_cve_context
    assert await svc.fetch_filtered_cves(user, db, AsyncMock(), show_remediated=True, search=cve_id) == []


async def test_fixed_rows_obey_later_filters_and_restricted_scope(fixed_cve_context):
    svc, user, db, sx = fixed_cve_context
    sx.get_cve_facts_bulk.return_value = {"CVE-FIXED": {"severity": 3, "cvss": 8.0, "epss_probability": 0.1}}
    items = await svc.fetch_filtered_cves(
        user, db, AsyncMock(), show_remediated=True, remediation_status="remediated", subscribed_only=True, severity=3
    )
    assert [i.cve_id for i in items] == ["CVE-FIXED"]
    assert await svc.fetch_filtered_cves(user, db, AsyncMock(), show_remediated=True, severity=4) == []
    assert (
        await svc.fetch_filtered_cves(
            user, db, AsyncMock(), show_remediated=True, restrict_namespaces=[("frontend", "cluster-b")]
        )
        == []
    )


async def test_reported_cve_is_not_duplicated_as_fixed(fixed_cve_context):
    svc, user, db, sx = fixed_cve_context
    sx.get_cves_for_namespaces.return_value = [{"cve_id": "CVE-FIXED", "severity": 3}]
    sx.get_cve_namespace_cluster_map.return_value = {"CVE-FIXED": {("cluster-a", "payments")}}
    items = await svc.fetch_filtered_cves(user, db, AsyncMock(), show_remediated=True, show_suppressed=True)
    assert len(items) == 1
    assert not items[0].no_longer_affected
    sx.get_cve_facts_bulk.assert_not_awaited()


def test_scoped_cve_rule_locations_lists_only_namespace_scoped_targets():
    from types import SimpleNamespace

    from app.services.cve_filter_service import scoped_cve_rule_locations

    scoped = SimpleNamespace(
        cve_id="CVE-1",
        scope={"mode": "namespace", "targets": [{"namespace": "a", "cluster_name": "c1"}]},
    )
    org_wide = SimpleNamespace(cve_id="CVE-2", scope={"mode": "all", "targets": []})
    legacy = SimpleNamespace(cve_id="CVE-3", scope=None)

    assert scoped_cve_rule_locations([scoped, org_wide, legacy]) == [("CVE-1", "a", "c1")]


async def test_alias_search_keeps_visibility_thresholds_and_remediated_rows(fixed_cve_context, monkeypatch):
    from app.services import cve_alias_service

    svc, user, db, sx = fixed_cve_context
    monkeypatch.setattr(
        cve_alias_service,
        "load_aliases",
        AsyncMock(return_value={"CVE-FIXED": ["Heartbleed"], "CVE-HIDDEN": ["Heartbleed"]}),
    )
    items = await svc.fetch_filtered_cves(user, db, AsyncMock(), show_remediated=True, search="HEART")
    assert [item.cve_id for item in items] == ["CVE-FIXED"]
    assert items[0].aliases == ["Heartbleed"]
    assert items[0].no_longer_affected is True
    args = sx.get_cves_for_namespaces.call_args.args
    assert args[1] == user.namespaces
    assert args[2:4] == (7.0, 0.5)
    assert "CVE-HIDDEN" not in args[4]
    assert await svc.fetch_filtered_cves(user, db, AsyncMock(), search="Heartbleed") == []
    assert await svc.fetch_filtered_cves(user, db, AsyncMock(), show_remediated=True, search="missing") == []
