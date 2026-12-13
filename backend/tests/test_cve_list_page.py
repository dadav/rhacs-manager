"""GET /cves pagination: filter and sort all candidates, enrich only the returned page.

``fetch_filtered_cve_page`` must return exactly the slice of the full
``fetch_filtered_cves(include_responsibility=True)`` list (same items, fields,
order and total) while resolving component names and responsibility labels only
for the page, in the same scope. Grouped views skip component names entirely.
"""

from unittest.mock import AsyncMock

import pytest

import app.services.cve_filter_service as svc

from .conftest import make_current_user

PAIRS = [("payments", "cluster-a"), ("frontend", "cluster-b")]
SEC_TEAM = make_current_user(is_sec_team=True, has_all_namespaces=True, user_id="sec-user")
TEAM = make_current_user(namespaces=[PAIRS[0]])
# cve_id -> (cvss, component names); severities differ so the default sort is deterministic.
CVES = {f"CVE-{n}": (float(n), [f"lib-{n}", "openssl" if n % 2 else "zlib"]) for n in range(1, 8)}


def _row(cve_id: str) -> dict:
    cvss, _components = CVES[cve_id]
    return {
        "cve_id": cve_id,
        "severity": 3,
        "cvss": cvss,
        "epss_probability": 0.5,
        "impact_score": 0.0,
        "fixable": False,
        "fixed_by": None,
        "affected_images": 1,
        "affected_deployments": 1,
        "first_seen": None,
    }


@pytest.fixture
def stubs(monkeypatch):
    from .test_risk_acceptance_scope_filter import _app_db

    calls: dict[str, list] = {"component_map": [], "labels": []}

    async def get_all_cves(_sx, *_args):
        return [_row(cve_id) for cve_id in CVES]

    async def get_cves_for_namespaces(_sx, _namespaces, *_args):
        return [_row(cve_id) for cve_id in CVES]

    async def list_namespaces(_sx):
        return [{"namespace": ns, "cluster_name": cl} for ns, cl in PAIRS]

    async def get_cve_component_map(_sx, cve_ids, namespaces):
        calls["component_map"].append((list(cve_ids), list(namespaces)))
        return {cve_id: CVES[cve_id][1] for cve_id in cve_ids}

    async def empty_map(*_args, **_kwargs):
        return {}

    async def labels(_app_db, _sx_db, items, scope_pairs):
        calls["labels"].append(([i.cve_id for i in items], list(scope_pairs)))
        for item in items:
            item.responsibility = "platform" if item.cve_id == "CVE-3" else "namespace"

    monkeypatch.setattr(svc.sx, "get_all_cves", get_all_cves)
    monkeypatch.setattr(svc.sx, "get_cves_for_namespaces", get_cves_for_namespaces)
    monkeypatch.setattr(svc.sx, "list_namespaces", list_namespaces)
    monkeypatch.setattr(svc.sx, "get_cve_component_map", get_cve_component_map)
    monkeypatch.setattr(svc.sx, "get_cve_namespace_cluster_map", empty_map)
    monkeypatch.setattr(svc, "_apply_responsibility_labels", labels)
    calls["app_db"] = _app_db
    return calls


@pytest.mark.parametrize("user", [SEC_TEAM, TEAM], ids=["org-wide", "team"])
@pytest.mark.parametrize("page, page_size", [(1, 3), (2, 3), (3, 3), (4, 3), (1, 50)])
@pytest.mark.parametrize("filters", [{}, {"sort_by": "cvss", "sort_desc": False}, {"component": "openssl"}])
async def test_page_equals_slice_of_full_list(stubs, user, page, page_size, filters):
    full = await svc.fetch_filtered_cves(user, stubs["app_db"](), AsyncMock(), include_responsibility=True, **filters)
    stubs["component_map"].clear()
    stubs["labels"].clear()

    items, total = await svc.fetch_filtered_cve_page(
        user, stubs["app_db"](), AsyncMock(), page=page, page_size=page_size, **filters
    )

    start = (page - 1) * page_size
    expected = full[start : start + page_size]
    assert total == len(full)
    assert [i.model_dump() for i in items] == [i.model_dump() for i in expected]
    page_ids = [i.cve_id for i in expected]
    # The component filter needs names for all candidates; otherwise only the page is looked up.
    lookups = [ids for ids, _ns in stubs["component_map"]]
    if "component" in filters:
        assert lookups == [list(CVES)]
    else:
        assert lookups == ([page_ids] if page_ids else [])
    if not page_ids:
        assert stubs["labels"] == []
        return
    # Page-local responsibility labels in the resolved scope.
    assert stubs["labels"] == [(page_ids, stubs["labels"][0][1])]
    assert all(pair in PAIRS for pair in stubs["labels"][0][1])


async def test_grouped_views_skip_component_names_but_keep_membership(stubs):
    with_names = await svc.fetch_filtered_cves(SEC_TEAM, stubs["app_db"](), AsyncMock())
    stubs["component_map"].clear()

    without = await svc.fetch_filtered_cves(SEC_TEAM, stubs["app_db"](), AsyncMock(), include_component_names=False)

    assert stubs["component_map"] == []
    assert [i.cve_id for i in without] == [i.cve_id for i in with_names]
    assert all(i.component_names == [] for i in without)
    assert all(i.component_names for i in with_names)


async def test_grouped_component_filter_still_matches_on_names(stubs):
    items = await svc.fetch_filtered_cves(
        SEC_TEAM, stubs["app_db"](), AsyncMock(), include_component_names=False, component="zlib"
    )

    assert {i.cve_id for i in items} == {"CVE-2", "CVE-4", "CVE-6"}
