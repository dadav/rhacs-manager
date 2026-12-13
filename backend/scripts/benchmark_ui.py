"""Local read-only API benchmark: from backend run `uv run python -m scripts.benchmark_ui`.

Uses local development databases only. No lifespan, jobs, HTTP listener or real
accounts. Measures end-to-end ASGI time, not network or browser rendering.
"""

import argparse
import asyncio
import logging
import statistics
import time
from pathlib import Path

import httpx
from fastapi import FastAPI
from sqlalchemy import event

from app import database
from app.auth.middleware import CurrentUser, UserRole, get_current_user
from app.routers import cves, dashboard
from app.stackrox import effective_scores, threat_signals, ui_snapshots

ROUTES = ("/cves", "/dashboard", "/cves/by-image", "/cves/fixes")
FETCH_HEADERS = {"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"}


def read_only(_dialect, _record, _args, options):
    options.setdefault("server_settings", {}).update(
        default_transaction_read_only="on", statement_timeout="120000", application_name="rhacs-ui-benchmark"
    )


def benchmark_app():
    for engine in (database.app_engine, database.stackrox_engine):
        if engine.url.host not in {"localhost", "127.0.0.1", "::1"}:
            raise RuntimeError("UI benchmark requires local development databases")
        event.listen(engine.sync_engine, "do_connect", read_only)
    api = FastAPI()
    api.include_router(cves.router)
    api.include_router(dashboard.router)
    user = CurrentUser(
        "00000000-0000-0000-0000-000000000001",
        "benchmark",
        "",
        UserRole.sec_team,
        [],
        onboarding_completed=True,
        has_all_namespaces=True,
    )
    api.dependency_overrides[get_current_user] = lambda: user
    return api


async def load_scores():
    for refresh in (effective_scores.refresh_effective_scores, threat_signals.refresh_threat_signals):
        async with database.StackRoxSessionLocal() as session:
            await refresh(session)


async def timed_get(client, path):
    start = time.perf_counter()
    response = await client.get(path)
    response.raise_for_status()
    return time.perf_counter() - start


async def measure(client, mode, runs):
    timings = {path: [] for path in ROUTES}
    for index in range(runs):
        if mode != "cold":
            await warm_snapshots()
        if mode == "parallel":
            samples = await asyncio.gather(*(timed_get(client, path) for path in ROUTES))
        else:
            samples = [await timed_get(client, path) for path in ROUTES]
        for path, elapsed in zip(ROUTES, samples, strict=True):
            timings[path].append(elapsed)
        print(mode, index + 1, *(f"{value:.3f}s" for value in samples), flush=True)
    print(mode, "median", *(f"{path}={statistics.median(values):.3f}s" for path, values in timings.items()), flush=True)


async def warm_snapshots():
    started = time.perf_counter()
    await ui_snapshots.refresh_ui_snapshots()
    names = (
        ui_snapshots.CVE_FACTS,
        ui_snapshots.LOCATIONS,
        ui_snapshots.TREND,
        ui_snapshots.IMAGES,
        ui_snapshots.COMPONENTS,
    )
    missing = [name for name in names if ui_snapshots.get_snapshot(name) is None]
    if missing:
        raise RuntimeError(f"No fresh snapshots for: {missing}")
    elapsed = time.perf_counter() - started
    if elapsed > 0.1:
        print(f"Refresh: {elapsed:.3f}s", flush=True)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--mode", choices=("cold", "warm", "parallel", "all", "cached"), default="all")
    parser.add_argument(
        "--compare", action="store_true", help="Compare cached responses to the live API on a static dataset."
    )
    options = parser.parse_args()
    if options.runs < 1:
        parser.error("--runs must be positive")
    logging.basicConfig(level=logging.WARNING)
    api = benchmark_app()
    statement_count = 0

    def count_statement(_conn, _cursor, _statement, _parameters, _context, _many):
        nonlocal statement_count
        statement_count += 1

    event.listen(database.stackrox_engine.sync_engine, "before_cursor_execute", count_statement)
    print("Route order:", *ROUTES, flush=True)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=api), base_url="http://localhost", headers=FETCH_HEADERS
        ) as client:
            await load_scores()
            for mode in ("cold", "warm", "parallel"):
                if options.mode in ("all", mode) or (options.mode == "cached" and mode != "cold"):
                    statement_count = 0
                    await measure(client, mode, options.runs)
                    print(f"{mode} Central statements including warmup: {statement_count}", flush=True)
                    status = Path("/proc/self/status")
                    if status.exists():
                        print(
                            *(
                                line
                                for line in status.read_text().splitlines()
                                if line.startswith(("VmHWM:", "VmRSS:"))
                            ),
                            flush=True,
                        )
            if options.compare:
                for path in ROUTES:
                    await warm_snapshots()
                    cached = await client.get(path)
                    live = await client.get(path, headers={"Sec-Fetch-Dest": "document"})
                    cached.raise_for_status()
                    live.raise_for_status()
                    if cached.json() != live.json():
                        raise RuntimeError(f"{path}: snapshot and live response differ")
                    print(path, "equal", flush=True)
    finally:
        event.remove(database.stackrox_engine.sync_engine, "before_cursor_execute", count_statement)
        await database.app_engine.dispose()
        await database.stackrox_engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
