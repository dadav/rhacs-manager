"""Image detail: summary cards use the scope-independent CVE scores."""

import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.i18n import ApiError
from app.routers import images as images_router
from app.schemas.cve import CveListItem, SeverityLevel
from app.stackrox import threat_signals
from tests.conftest import make_current_user


def _app_db() -> AsyncMock:
    db = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = None
    result.__iter__ = lambda self: iter([])
    db.execute.return_value = result
    return db


def _cve_row(cve_id: str, cvss: float, severity: int) -> dict:
    return {
        "cve_id": cve_id,
        "severity": severity,
        "cvss": cvss,
        "epss_probability": 0.5,
        "impact_score": 0.0,
        "fixable": False,
        "fixed_by": None,
        "affected_deployments": 1,
        "first_seen": None,
        "published_on": None,
        "fix_available_since": None,
    }


def _candidate(cve_id: str) -> CveListItem:
    return CveListItem(
        cve_id=cve_id,
        severity=SeverityLevel.IMPORTANT,
        cvss=7.0,
        epss_probability=0.5,
        impact_score=0.0,
        fixable=False,
        fixed_by=None,
        affected_images=1,
        affected_deployments=1,
        first_seen=None,
    )


@pytest.fixture
def patch_fetch():
    """Canonical /cves set for the image's namespaces (membership source of the image CVE list)."""
    with patch.object(
        images_router, "fetch_filtered_cves", AsyncMock(return_value=[_candidate("CVE-A"), _candidate("CVE-B")])
    ) as mock_fetch:
        yield mock_fetch


@pytest.fixture
def patch_sx(patch_fetch):
    with patch.object(images_router, "sx") as mock_sx:
        # StackRox's own per-image topcvss is stale (0.0) after a feed update.
        mock_sx.get_image_metadata = AsyncMock(
            return_value={"id": "sha256:abc", "name_fullname": "registry/app:1", "topcvss": 0.0}
        )
        mock_sx.get_image_layers = AsyncMock(return_value=[])
        mock_sx.get_image_cve_timeline = AsyncMock(return_value=[])
        mock_sx.get_cves_for_image = AsyncMock(return_value=[])
        mock_sx.get_image_namespaces = AsyncMock(return_value=[("payments", "cluster-a")])
        yield mock_sx


async def _detail():
    return await images_router.get_image_detail(
        image_id="sha256:abc",
        cluster=None,
        namespace=None,
        ignore_thresholds=False,
        current_user=make_current_user(is_sec_team=True, has_all_namespaces=True),
        app_db=_app_db(),
        sx_db=AsyncMock(),
    )


async def test_top_cvss_comes_from_effective_cve_scores(patch_sx):
    patch_sx.get_cves_for_image.return_value = [_cve_row("CVE-A", 8.1, 4), _cve_row("CVE-B", 5.0, 2)]

    detail = await _detail()

    assert detail.top_cvss == 8.1
    assert detail.critical_cves == 1


async def test_top_cvss_is_zero_without_cves(patch_sx):
    detail = await _detail()

    assert detail.top_cvss == 0.0


# --- canonical membership and threat signals ---


def _fail_cold_load() -> None:
    """No snapshot and a cold load that just failed (cooldown active)."""
    threat_signals.reset_threat_signals()
    threat_signals._last_failed_at = time.monotonic()


async def test_image_cves_use_canonical_set_of_image_namespaces(patch_sx, patch_fetch):
    patch_sx.get_cves_for_image.return_value = [_cve_row("CVE-A", 8.1, 4)]

    await _detail()

    fetch_kwargs = patch_fetch.call_args.kwargs
    assert fetch_kwargs["restrict_namespaces"] == [("payments", "cluster-a")]
    assert fetch_kwargs["include_kev"] is True
    assert patch_sx.get_cves_for_image.call_args.kwargs["allowed_cve_ids"] == ["CVE-A", "CVE-B"]


async def test_image_without_namespaces_lists_nothing(patch_sx, patch_fetch):
    patch_sx.get_image_namespaces.return_value = []

    detail = await _detail()

    assert detail.cves == [] and detail.cve_count == 0
    patch_fetch.assert_not_called()
    patch_sx.get_cves_for_image.assert_not_called()


async def test_empty_canonical_set_never_queries_unrestricted(patch_sx, patch_fetch):
    patch_fetch.return_value = []

    detail = await _detail()

    assert detail.cves == []
    patch_sx.get_cves_for_image.assert_not_called()


async def test_image_cves_carry_threat_signals(patch_sx):
    threat_signals.set_threat_signals([{"cve_id": "CVE-A", "is_kev": True, "known_ransomware_campaign": False}])
    patch_sx.get_cves_for_image.return_value = [_cve_row("CVE-A", 8.1, 4), _cve_row("CVE-B", 5.0, 2)]

    detail = await _detail()

    flags = {c.cve_id: (c.is_kev, c.known_ransomware_campaign) for c in detail.cves}
    assert flags == {"CVE-A": (True, False), "CVE-B": (None, None)}


async def test_image_detail_answers_503_without_threat_signals(patch_sx):
    _fail_cold_load()

    with pytest.raises(ApiError) as exc:
        await _detail()
    assert exc.value.status_code == 503


async def test_missing_image_is_404_before_threat_signals(patch_sx):
    _fail_cold_load()
    patch_sx.get_image_metadata.return_value = None

    with pytest.raises(ApiError) as exc:
        await _detail()
    assert exc.value.status_code == 404
