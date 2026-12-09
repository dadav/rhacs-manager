"""Prometheus metrics setup and scheduler-job instrumentation.

Central place for all Prometheus state in the app:
- HTTP request metrics are auto-collected by prometheus-fastapi-instrumentator
  and exposed on /metrics (unauthenticated, app-level, same port as the rest
  of the API).
- Scheduler jobs use instrument_job() to record duration, run count by status,
  and last-success timestamp.
- Business KPIs (app.services.business_metrics) live only in BUSINESS_REGISTRY and
  are served on a separate worker-only port (ADR 0012). They carry namespace
  labels, so they must never be registered in the default registry that backs
  the unauthenticated /metrics on the API port.
"""

import logging
import time
from collections.abc import Awaitable, Callable
from functools import wraps
from typing import TypeVar

from fastapi import FastAPI
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, start_http_server
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector
from prometheus_fastapi_instrumentator import Instrumentator

from .config import settings as app_settings
from .services.business_metrics import METRIC_SPECS, BusinessMetrics

logger = logging.getLogger(__name__)

SCHEDULER_JOB_DURATION = Histogram(
    "rhacs_manager_scheduler_job_duration_seconds",
    "Wall-clock duration of an APScheduler job invocation.",
    labelnames=("job",),
)

SCHEDULER_JOB_RUNS = Counter(
    "rhacs_manager_scheduler_job_runs_total",
    "Total APScheduler job invocations, partitioned by outcome.",
    labelnames=("job", "status"),
)

SCHEDULER_LAST_SUCCESS = Gauge(
    "rhacs_manager_scheduler_job_last_success_timestamp_seconds",
    "Unix timestamp of the most recent successful run of an APScheduler job.",
    labelnames=("job",),
)


F = TypeVar("F", bound=Callable[..., Awaitable[None]])


def instrument_job(job_name: str) -> Callable[[F], F]:
    """Decorator that records duration, run-count, and last-success for an async job."""
    # Pre-create labeled child series so they appear in /metrics before the first run.
    SCHEDULER_JOB_RUNS.labels(job=job_name, status="success")
    SCHEDULER_JOB_RUNS.labels(job=job_name, status="failure")
    SCHEDULER_JOB_DURATION.labels(job=job_name)

    def decorator(func: F) -> F:
        @wraps(func)
        async def wrapper(*args, **kwargs):
            start = time.monotonic()
            try:
                result = await func(*args, **kwargs)
            except Exception:
                SCHEDULER_JOB_RUNS.labels(job=job_name, status="failure").inc()
                SCHEDULER_JOB_DURATION.labels(job=job_name).observe(time.monotonic() - start)
                raise
            SCHEDULER_JOB_RUNS.labels(job=job_name, status="success").inc()
            SCHEDULER_JOB_DURATION.labels(job=job_name).observe(time.monotonic() - start)
            SCHEDULER_LAST_SUCCESS.labels(job=job_name).set(time.time())
            return result

        return wrapper  # type: ignore[return-value]

    return decorator


def setup_metrics(app: FastAPI) -> None:
    """Mount /metrics on the app when metrics_enabled is true.

    The endpoint is mounted at the app root (not under /api) so it does not
    pass through the auth dependency on routers. It is intentionally
    unauthenticated — restrict access via NetworkPolicy if needed.
    """
    if not app_settings.metrics_enabled:
        logger.info("Prometheus metrics disabled (METRICS_ENABLED=false)")
        return

    instrumentator = Instrumentator(
        should_group_status_codes=False,
        should_ignore_untemplated=True,
        should_instrument_requests_inprogress=True,
        inprogress_labels=True,
        excluded_handlers=["/health", "/ready", "/metrics"],
    )
    instrumentator.instrument(app).expose(
        app,
        endpoint="/metrics",
        include_in_schema=False,
    )
    logger.info("Prometheus metrics exposed at /metrics")


BUSINESS_LAST_SUCCESS_METRIC = "rhacs_manager_business_metrics_last_success_timestamp_seconds"


class BusinessMetricsCollector(Collector):
    """Serves the last published KPI snapshot.

    The HTTP server runs in its own thread, so publish() swaps one immutable tuple
    reference: a scrape sees either the old or the new snapshot, never a mix or an
    empty in-between state. A failed refresh simply keeps the previous snapshot.
    """

    def __init__(self) -> None:
        self._state: tuple[BusinessMetrics, float | None] = ({}, None)

    def publish(self, metrics: BusinessMetrics, timestamp: float) -> None:
        self._state = (metrics, timestamp)

    def collect(self):
        metrics, last_success = self._state
        for spec in METRIC_SPECS:
            family = GaugeMetricFamily(spec.name, spec.documentation, labels=spec.labelnames)
            for label_values, value in sorted(metrics.get(spec.name, {}).items()):
                family.add_metric(list(label_values), value)
            yield family
        freshness = GaugeMetricFamily(
            BUSINESS_LAST_SUCCESS_METRIC,
            "Unix timestamp of the last successful business metrics refresh (absent before the first one).",
        )
        if last_success is not None:
            freshness.add_metric([], last_success)
        yield freshness


BUSINESS_REGISTRY = CollectorRegistry(auto_describe=True)
BUSINESS_COLLECTOR = BusinessMetricsCollector()
BUSINESS_REGISTRY.register(BUSINESS_COLLECTOR)


def start_business_metrics_server(port: int) -> None:
    """Serve BUSINESS_REGISTRY on its own port in a daemon thread (worker only)."""
    start_http_server(port, registry=BUSINESS_REGISTRY)
    logger.info("Business metrics exposed", extra={"port": port, "path": "/metrics"})
