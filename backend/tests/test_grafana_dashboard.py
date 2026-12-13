"""Importable Grafana dashboard in docs/deployment: structure and PromQL invariants."""

import json
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

from app.metrics import BUSINESS_LAST_SUCCESS_METRIC
from app.services.business_metrics import LOCATION_CLUSTER, LOCATION_NAMESPACE, METRIC_NAMES, METRIC_SPECS

REPO_ROOT = Path(__file__).resolve().parents[2]
DASHBOARD_PATH = REPO_ROOT / "docs" / "deployment" / "rhacs-manager-dashboard.json"
MONITORING_DOC = REPO_ROOT / "docs" / "deployment" / "monitoring.md"

DATASOURCE = {"type": "prometheus", "uid": "${DS_PROMETHEUS}"}
LOCATION_METRICS = frozenset(spec.name for spec in METRIC_SPECS if LOCATION_CLUSTER in spec.labelnames)
# Per-location values of these metrics overlap (one CVE or user in several namespaces),
# so location selectors must stay grouped by cluster and namespace.
NON_ADDITIVE_LOCATION_METRICS = frozenset({"rhacs_manager_open_cves", "rhacs_manager_namespace_active_users"})
ORG_MATCHERS = ('affected_cluster="*"', 'affected_namespace="*"')
LOCATION_MATCHERS = (
    'affected_cluster=~"$cluster"',
    'affected_namespace=~"$namespace"',
    'affected_cluster!="*"',
    'affected_namespace!="*"',
)
SELECTOR = re.compile(r"(rhacs_manager_[a-z_]+)(\{[^}]*\})?")
BY_CLAUSE = re.compile(r"\bby\s*\(([^)]*)\)")


@pytest.fixture(scope="module")
def dashboard() -> dict:
    return json.loads(DASHBOARD_PATH.read_text(encoding="utf-8"))


def _panels(panels: list[dict]) -> Iterator[dict]:
    for panel in panels:
        yield panel
        yield from _panels(panel.get("panels", []))


def _exprs(dashboard: dict) -> list[tuple[str, str]]:
    return [
        (panel["title"], target["expr"])
        for panel in _panels(dashboard["panels"])
        for target in panel.get("targets", [])
    ]


def test_dashboard_is_classic_import_model_with_prometheus_input(dashboard: dict) -> None:
    assert dashboard["title"] == "RHACS Manager · Business Overview"
    assert dashboard["time"] == {"from": "now-30d", "to": "now"}
    assert dashboard["refresh"] == "5m"
    assert [entry["name"] for entry in dashboard["__inputs"]] == ["DS_PROMETHEUS"]
    assert dashboard["__inputs"][0]["pluginId"] == "prometheus"
    assert chr(0x2014) not in DASHBOARD_PATH.read_text(encoding="utf-8")


def test_panel_ids_are_unique_and_all_queries_use_the_import_datasource(dashboard: dict) -> None:
    panels = list(_panels(dashboard["panels"]))
    ids = [panel["id"] for panel in panels]
    assert len(ids) == len(set(ids))
    for panel in panels:
        if panel["type"] == "row":
            continue
        assert panel["datasource"] == DATASOURCE, panel["title"]
        assert panel["targets"], panel["title"]
        for target in panel["targets"]:
            assert target["datasource"] == DATASOURCE, panel["title"]


def test_stats_query_the_range_end_instead_of_showing_stale_values(dashboard: dict) -> None:
    for panel in _panels(dashboard["panels"]):
        if panel["type"] == "stat":
            for target in panel["targets"]:
                assert target["instant"] and not target["range"], panel["title"]


def test_filters_and_activity_window(dashboard: dict) -> None:
    variables = {variable["name"]: variable for variable in dashboard["templating"]["list"]}
    assert set(variables) == {"cluster", "namespace", "window"}
    for name in ("cluster", "namespace"):
        assert variables[name]["multi"] is True
        assert variables[name]["includeAll"] is True
        assert variables[name]["current"]["value"] == ["$__all"]
    assert 'affected_cluster=~"$cluster"' in variables["namespace"]["query"]
    assert [option["value"] for option in variables["window"]["options"]] == ["1d", "7d", "30d"]
    assert variables["window"]["current"]["value"] == "7d"


def test_every_exported_business_metric_is_visualized(dashboard: dict) -> None:
    used = {match.group(1) for _, expr in _exprs(dashboard) for match in SELECTOR.finditer(expr)}
    assert used == METRIC_NAMES | {BUSINESS_LAST_SUCCESS_METRIC}


def test_location_and_org_wide_selectors_never_mix(dashboard: dict) -> None:
    for title, expr in _exprs(dashboard):
        for match in SELECTOR.finditer(expr):
            name, matchers = match.group(1), match.group(2) or ""
            if name not in LOCATION_METRICS:
                assert "affected_" not in matchers, title
                continue
            is_org = all(matcher in matchers for matcher in ORG_MATCHERS)
            is_location = all(matcher in matchers for matcher in LOCATION_MATCHERS)
            assert is_org != is_location, f"{title}: {matchers}"
            if is_org:
                assert "$cluster" not in matchers and "$namespace" not in matchers, title
            if is_location and name in NON_ADDITIVE_LOCATION_METRICS:
                assert f"by ({LOCATION_CLUSTER}, {LOCATION_NAMESPACE})" in expr, title


def test_namespaces_are_always_grouped_with_their_cluster(dashboard: dict) -> None:
    for title, expr in _exprs(dashboard):
        for clause in BY_CLAUSE.findall(expr):
            labels = {label.strip() for label in clause.split(",")}
            assert LOCATION_NAMESPACE not in labels or LOCATION_CLUSTER in labels, title
            assert not labels & {"namespace", "cluster", "exported_namespace"}, title


def test_gauges_are_not_treated_as_counters_and_gaps_stay_visible(dashboard: dict) -> None:
    for title, expr in _exprs(dashboard):
        assert not re.search(r"\b(increase|rate|irate)\(", expr), title
        assert "vector(0)" not in expr, title
    for panel in _panels(dashboard["panels"]):
        if panel["type"] == "timeseries":
            assert panel["fieldConfig"]["defaults"]["custom"]["spanNulls"] is False, panel["title"]


def test_durations_divide_aggregated_sum_by_positive_aggregated_count(dashboard: dict) -> None:
    for title, expr in _exprs(dashboard):
        if "rhacs_manager_remediation_duration_seconds_sum" in expr:
            assert expr.count(") > 0)") == 1, title
            assert expr.endswith("/ 86400"), title


def test_monitoring_doc_links_the_dashboard() -> None:
    assert "(rhacs-manager-dashboard.json)" in MONITORING_DOC.read_text(encoding="utf-8")
