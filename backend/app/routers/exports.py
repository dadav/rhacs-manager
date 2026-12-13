"""CVE export (PDF/Excel/CSV) and Excel import for batch risk acceptance creation."""

import logging
from collections import defaultdict
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from ..auth.middleware import CurrentUser, get_current_user
from ..deps import get_app_db, get_stackrox_db
from ..exports.excel_generator import parse_import_excel
from ..mail import service as mail_svc
from ..models.risk_acceptance import RiskAcceptance, RiskStatus
from ..notifications import service as notif_svc
from ..schemas.cve import VulnOrigin
from ..schemas.risk_acceptance import RiskScope, RiskScopeTarget
from ..services import cve_subscription_service as sub_svc
from ..services.audit_service import log_action
from ..services.cve_alias_service import load_aliases
from ..services.cve_export_service import load_export_rows, resolve_export_namespaces
from ..services.risk_acceptance_service import is_single_team_scope, scope_key, validate_and_resolve_scope
from ..stackrox import queries as sx

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/exports", tags=["exports"])

MAX_UPLOAD_SIZE = 10 * 1024 * 1024  # 10 MB

# Localized error/status messages for the import endpoint
_IMPORT_MESSAGES: dict[str, dict[str, str]] = {
    "de": {
        "sec_team_forbidden": "Security-Team kann keine Risikoakzeptanzen importieren",
        "no_namespaces": "Keine Namespaces zugeordnet",
        "file_too_large": "Datei zu groß (max. {max_mb} MB)",
        "invalid_cve_id": "Ungültige CVE-ID",
        "justification_too_short": "Begründung zu kurz (min. 10 Zeichen)",
        "justification_too_long": "Begründung zu lang (max. 5000 Zeichen)",
        "cve_not_found": "CVE in Ihren Namespaces nicht gefunden",
        "scope_failed": "Scope konnte nicht aufgelöst werden",
        "duplicate_ra": "Aktive Risikoakzeptanz für diesen Scope existiert bereits",
        "invalid_expiry": "Ungültiges Ablaufdatum (JJJJ-MM-TT erwartet)",
        "conflicting_expiry": "Widersprüchliche Ablaufdaten innerhalb der Gruppe",
        "namespace_label": "Namespace(s)",
        "error_prefix": "Fehler",
    },
    "en": {
        "sec_team_forbidden": "Security team cannot import risk acceptances",
        "no_namespaces": "No namespaces assigned",
        "file_too_large": "File too large (max. {max_mb} MB)",
        "invalid_cve_id": "Invalid CVE ID",
        "justification_too_short": "Justification too short (min. 10 characters)",
        "justification_too_long": "Justification too long (max. 5000 characters)",
        "cve_not_found": "CVE not found in your namespaces",
        "scope_failed": "Could not resolve scope",
        "duplicate_ra": "Active risk acceptance for this scope already exists",
        "invalid_expiry": "Invalid expiry date (expected YYYY-MM-DD)",
        "conflicting_expiry": "Conflicting expiry dates within the group",
        "namespace_label": "namespace(s)",
        "error_prefix": "Error",
    },
}


def _msg(lang: str) -> dict[str, str]:
    return _IMPORT_MESSAGES.get(lang, _IMPORT_MESSAGES["de"])


async def export_filters(
    search: str | None = Query(None),
    severity: int | None = Query(None),
    fixable: bool | None = Query(None),
    prioritized_only: bool = Query(False),
    sort_by: str = Query("severity"),
    sort_desc: bool = Query(True),
    cvss_min: float | None = Query(None, ge=0, le=10),
    epss_min: float | None = Query(None, ge=0, le=1),
    component: str | None = Query(None),
    origin: VulnOrigin | None = Query(None),
    risk_status: str | None = Query(None),
    cluster: str | None = Query(None),
    namespace: str | None = Query(None),
    age_min: int | None = Query(None, ge=0),
    age_max: int | None = Query(None, ge=0),
    deployment: str | None = Query(None),
    show_suppressed: bool = Query(False),
    remediation_status: str | None = Query(None),
    show_remediated: bool = Query(False),
    fix_overdue: bool = Query(False),
    deployment_id: str | None = Query(None),
    ignore_thresholds: bool = Query(False),
    subscribed_only: bool = Query(False),
    kev_only: bool = Query(False),
    ransomware_only: bool = Query(False),
) -> dict:
    """Query filters shared by every CVE export; keys are `fetch_filtered_cves` kwargs (same filters as GET /cves)."""
    return {
        "search": search,
        "severity": severity,
        "fixable": fixable,
        "prioritized_only": prioritized_only,
        "sort_by": sort_by,
        "sort_desc": sort_desc,
        "cvss_min": cvss_min,
        "epss_min": epss_min,
        "component": component,
        "origin": origin,
        "risk_status": risk_status,
        "cluster": cluster,
        "namespace": namespace,
        "age_min": age_min,
        "age_max": age_max,
        "deployment": deployment,
        "show_suppressed": show_suppressed,
        "remediation_status": remediation_status,
        "show_remediated": show_remediated,
        "fix_overdue": fix_overdue,
        "deployment_id": deployment_id,
        "ignore_thresholds": ignore_thresholds,
        "subscribed_only": subscribed_only,
        "kev_only": kev_only,
        "ransomware_only": ransomware_only,
    }


@router.get("/pdf")
async def export_pdf(
    request: Request,
    filters: dict = Depends(export_filters),
    lang: str = Query("de"),
    current_user: CurrentUser = Depends(get_current_user),
    app_db: AsyncSession = Depends(get_app_db),
    sx_db: AsyncSession = Depends(get_stackrox_db),
) -> Response:
    rows = await load_export_rows(current_user, app_db, sx_db, export_format="pdf", include_kev=True, **filters)

    now = datetime.utcnow()
    origin = filters["origin"]
    pdf_metadata = {
        "username": current_user.display_name or current_user.email or current_user.id,
        "created_at": now,
        "filters": {
            "search": filters["search"],
            "severity": filters["severity"],
            "fixable": filters["fixable"],
            "prioritized_only": filters["prioritized_only"],
            "cvss_min": filters["cvss_min"],
            "epss_min": filters["epss_min"],
            "component": filters["component"],
            "origin": origin.value if origin else None,
            "risk_status": filters["risk_status"],
            "cluster": filters["cluster"],
            "namespace": filters["namespace"],
            "kev_only": filters["kev_only"],
            "ransomware_only": filters["ransomware_only"],
        },
    }
    pdf_bytes = await run_in_threadpool(
        request.app.state.export_renderer.render, "pdf", rows, metadata=pdf_metadata, lang=lang
    )
    today = now.strftime("%Y-%m-%d")
    filename = "cve-report" if lang == "en" else "cve-bericht"

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}-{today}.pdf"'},
    )


@router.get("/excel")
async def export_excel(
    request: Request,
    filters: dict = Depends(export_filters),
    lang: str = Query("de"),
    current_user: CurrentUser = Depends(get_current_user),
    app_db: AsyncSession = Depends(get_app_db),
    sx_db: AsyncSession = Depends(get_stackrox_db),
) -> Response:
    rows = await load_export_rows(current_user, app_db, sx_db, export_format="excel", include_kev=True, **filters)

    xlsx_bytes = await run_in_threadpool(request.app.state.export_renderer.render, "excel", rows, lang=lang)
    today = datetime.utcnow().strftime("%Y-%m-%d")

    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="cve-export-{today}.xlsx"'},
    )


@router.get("/csv")
async def export_csv(
    request: Request,
    filters: dict = Depends(export_filters),
    lang: str = Query("de"),
    current_user: CurrentUser = Depends(get_current_user),
    app_db: AsyncSession = Depends(get_app_db),
    sx_db: AsyncSession = Depends(get_stackrox_db),
) -> Response:
    rows = await load_export_rows(current_user, app_db, sx_db, export_format="csv", include_kev=True, **filters)

    csv_bytes = await run_in_threadpool(request.app.state.export_renderer.render, "csv", rows, lang=lang)
    today = datetime.utcnow().strftime("%Y-%m-%d")

    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="cve-export-{today}.csv"'},
    )


@router.post("/excel/import")
async def import_excel(
    file: UploadFile,
    background_tasks: BackgroundTasks,
    confirm: bool = Query(False),
    lang: str = Query("de"),
    current_user: CurrentUser = Depends(get_current_user),
    app_db: AsyncSession = Depends(get_app_db),
    sx_db: AsyncSession = Depends(get_stackrox_db),
) -> dict:
    m = _msg(lang)

    # Only non-sec-team can import
    if current_user.is_sec_team:
        raise HTTPException(403, m["sec_team_forbidden"])
    if not current_user.has_namespaces:
        raise HTTPException(400, m["no_namespaces"])

    # Validate file size
    content = await file.read()
    if len(content) > MAX_UPLOAD_SIZE:
        raise HTTPException(400, m["file_too_large"].format(max_mb=MAX_UPLOAD_SIZE // (1024 * 1024)))

    # Parse
    try:
        parsed_rows = parse_import_excel(content, lang)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None

    if not parsed_rows:
        return {"items": [], "total_valid": 0, "total_invalid": 0}

    # Group by (cve_id, justification) to derive scope
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in parsed_rows:
        key = (row["cve_id"], row["justification"])
        groups[key].append(row)

    preview_items: list[dict] = []
    # Wildcard users carry no explicit pairs: resolve their visibility once.
    visible_pairs = await resolve_export_namespaces(current_user, sx_db)

    for (cve_id, justification), group_rows in groups.items():
        errors: list[str] = []

        # Validate CVE ID format
        if not cve_id or not cve_id.startswith("CVE-"):
            errors.append(m["invalid_cve_id"])

        # Validate justification length
        if len(justification) < 10:
            errors.append(m["justification_too_short"])
        elif len(justification) > 5000:
            errors.append(m["justification_too_long"])

        expires_at = group_rows[0].get("expires_at")
        if any(row.get("expiry_invalid") for row in group_rows):
            errors.append(m["invalid_expiry"])
        if len({row.get("expires_at") for row in group_rows}) > 1:
            errors.append(m["conflicting_expiry"])

        # Determine scope: namespace scope from user's affected namespaces
        scope_summary = ""
        resolved_scope = None

        if not errors:
            try:
                deployments = await sx.get_affected_deployments(sx_db, cve_id, visible_pairs)
                if not deployments:
                    errors.append(m["cve_not_found"])
                else:
                    # Always use namespace scope covering all affected namespaces
                    ns_set = {(d["cluster_name"], d["namespace"]) for d in deployments}
                    scope_targets = [RiskScopeTarget(cluster_name=cl, namespace=ns) for cl, ns in sorted(ns_set)]
                    resolved_scope = RiskScope(mode="namespace", targets=scope_targets)
                    scope_summary = f"namespace ({len(ns_set)} {m['namespace_label']})"

                    # Validate scope against deployments
                    try:
                        resolved_scope = validate_and_resolve_scope(resolved_scope, deployments)
                    except HTTPException as e:
                        errors.append(str(e.detail))
                        resolved_scope = None

            except Exception as e:
                errors.append(f"{m['error_prefix']}: {str(e)}")

        valid = len(errors) == 0

        item = {
            "cve_id": cve_id,
            "justification": justification[:100] + ("..." if len(justification) > 100 else ""),
            "justification_full": justification,
            "scope": scope_summary,
            "expires_at": expires_at.isoformat() if expires_at else None,
            "valid": valid,
            "errors": errors,
            "row_count": len(group_rows),
        }

        if resolved_scope:
            item["_resolved_scope"] = resolved_scope

        preview_items.append(item)

    candidates = [item for item in preview_items if item["valid"] and item.get("_resolved_scope")]
    if candidates:
        existing = await app_db.execute(
            select(RiskAcceptance).where(
                RiskAcceptance.cve_id.in_({item["cve_id"] for item in candidates}),
                RiskAcceptance.status.in_([RiskStatus.requested, RiskStatus.approved]),
            )
        )
        occupied = {(ra.cve_id, ra.scope_key) for ra in existing.scalars().all()}
        for item in candidates:
            key = (item["cve_id"], scope_key(item["_resolved_scope"]))
            if key in occupied:
                item["valid"] = False
                item["errors"].append(m["duplicate_ra"])
            else:
                occupied.add(key)

    aliases = await load_aliases(app_db, [item["cve_id"] for item in preview_items if item.get("_resolved_scope")])
    for item in preview_items:
        item["aliases"] = aliases.get(item["cve_id"], []) if item.get("_resolved_scope") else []

    total_valid = sum(1 for i in preview_items if i["valid"])
    total_invalid = sum(1 for i in preview_items if not i["valid"])

    if not confirm:
        # Preview mode — strip internal fields
        return {
            "items": [{k: v for k, v in item.items() if not k.startswith("_")} for item in preview_items],
            "total_valid": total_valid,
            "total_invalid": total_invalid,
        }

    # Confirm mode — create risk acceptances
    created: list[dict] = []
    failed: list[dict] = []
    requested_count = 0

    for item in preview_items:
        if not item["valid"]:
            failed.append({"cve_id": item["cve_id"], "aliases": item["aliases"], "error": "; ".join(item["errors"])})
            continue

        resolved_scope = item.get("_resolved_scope")
        if not resolved_scope:
            failed.append({"cve_id": item["cve_id"], "aliases": item["aliases"], "error": m["scope_failed"]})
            continue

        sk = scope_key(resolved_scope)

        # Same rule as the create endpoint: single-team scopes auto-approve.
        single_team = is_single_team_scope(resolved_scope)

        ra = RiskAcceptance(
            cve_id=item["cve_id"],
            status=RiskStatus.approved if single_team else RiskStatus.requested,
            justification=item["justification_full"],
            scope=resolved_scope.model_dump(mode="json"),
            scope_key=sk,
            expires_at=datetime.fromisoformat(item["expires_at"]) if item.get("expires_at") else None,
            created_by=current_user.id,
            reviewed_at=datetime.utcnow() if single_team else None,
        )
        app_db.add(ra)
        await app_db.flush()

        await log_action(app_db, current_user.id, "risk_acceptance_imported", "risk_acceptance", str(ra.id))
        if single_team:
            await log_action(app_db, current_user.id, "risk_acceptance_auto_approved", "risk_acceptance", str(ra.id))
        await sub_svc.broadcast_subscription_event(
            app_db,
            sx_db,
            cve_id=ra.cve_id,
            kind="risk_acceptance",
            params={"status": ra.status.value},
            link=f"/risk-acceptances/{ra.id}",
            actor_id=current_user.id,
            scope=sub_svc.risk_acceptance_scope_pairs(ra.scope),
        )
        created.append({"cve_id": item["cve_id"], "aliases": item["aliases"], "ra_id": str(ra.id)})
        if not single_team:
            requested_count += 1

    # One summary per sec-team recipient per import, built before commit (primitives only).
    review_jobs = await notif_svc.prepare_risk_import_review_emails(
        app_db,
        request_count=requested_count,
        requester_name=current_user.display_name,
    )
    if created:
        await app_db.commit()
        if review_jobs:
            background_tasks.add_task(mail_svc.send_risk_review_emails, review_jobs)

    logger.info(
        "Excel import by %s: %d created (%d awaiting review), %d failed",
        current_user.id,
        len(created),
        requested_count,
        len(failed),
    )

    return {"created": created, "failed": failed}
