"""OpenShift Lightspeed client for the CVE impact analysis (ADR 0014).

One analysis is one new, non-streaming ``POST /v1/query`` without conversation
id and without automatic retries. Only the hub backend calls Lightspeed, with the
projected service account token of its own service account (read on every call,
so kubelet rotation is picked up). HTTPS is mandatory and redirects are refused.

Logs carry duration, HTTP status and error class. An ``invalid_response`` also
carries the fixed name of the failed check (``reason``) and, for a bad list, the
fixed list key (``field``). Logs never carry prompt or answer text, raw
validation errors or the token.
"""

import asyncio
import json
import logging
import secrets
import ssl
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from pydantic import ValidationError

from ..config import settings
from ..i18n import ApiError
from ..schemas.impact_analysis import ImpactAnalysisSections

logger = logging.getLogger(__name__)

QUERY_PATH = "/v1/query"
LIST_KEYS = ("impacts", "prerequisites", "recommendations", "open_questions")

# error class -> (HTTP status, i18n code)
ERRORS: dict[str, tuple[int, str]] = {
    "configuration": (503, "lightspeed_configuration_error"),
    "context_too_large": (422, "lightspeed_context_too_large"),
    "timeout": (504, "lightspeed_timeout"),
    "unreachable": (502, "lightspeed_unreachable"),
    "invalid_response": (502, "lightspeed_invalid_response"),
    "upstream_error": (502, "lightspeed_upstream_error"),
}


class LightspeedFailure(Exception):
    """``reason`` and ``field`` are fixed identifiers, never response content."""

    def __init__(self, error_class: str, reason: str | None = None, field: str | None = None) -> None:
        super().__init__(error_class)
        self.error_class = error_class
        self.reason = reason
        self.field = field

    @property
    def diagnostics(self) -> dict[str, str]:
        if self.error_class != "invalid_response" or self.reason is None:
            return {}
        if self.reason == "invalid_list" and self.field in LIST_KEYS:
            return {"reason": self.reason, "field": self.field}
        return {"reason": self.reason}


@dataclass(frozen=True)
class LightspeedConfig:
    query_url: str
    token: str
    verify: ssl.SSLContext | bool
    timeout_seconds: int


# Fixed prompt templates per UI language; str.format placeholders {begin}, {end}, {findings}.
PROMPT_DIR = Path(__file__).parent / "lightspeed_prompts"
PROMPTS = {lang: (PROMPT_DIR / f"{lang}.txt").read_text(encoding="utf-8") for lang in ("de", "en")}


def build_prompt(payload: dict[str, Any], language: str, nonce: str | None = None) -> str:
    """Fixed prompt in the request language with the findings as delimited data.

    The random nonce in the markers keeps text inside the findings from closing
    the data block.
    """
    marker = nonce or secrets.token_hex(8)
    template = PROMPTS.get(language, PROMPTS["de"])
    return template.format(
        begin=f"BEGIN_RHACS_FINDINGS_{marker}",
        end=f"END_RHACS_FINDINGS_{marker}",
        findings=json.dumps(payload, ensure_ascii=False, indent=2),
    )


def _clean_list(key: str, value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise LightspeedFailure("invalid_response", "invalid_list", key)
    return [item.strip() for item in value if item.strip()]


def _decode_analysis(text: str) -> dict[str, Any]:
    """Only complete missing closing delimiters after a complete value."""
    start = text.find("{")
    if start < 0:
        raise LightspeedFailure("invalid_response", "no_json_object")
    candidate = text[start:].rstrip().removesuffix("```").rstrip()
    try:
        data, end = json.JSONDecoder().raw_decode(candidate)
    except json.JSONDecodeError:
        body = candidate.removesuffix("}").rstrip()
        if body.endswith(('"', "]")):
            for closing in ("}", "]}"):
                try:
                    data = json.loads(body + closing)
                except json.JSONDecodeError:
                    continue
                if next(reversed(data)) in ("summary", *LIST_KEYS):
                    return data
        raise LightspeedFailure("invalid_response", "invalid_analysis_json") from None
    if "{" in candidate[end:] or "}" in candidate[end:]:
        raise LightspeedFailure("invalid_response", "invalid_analysis_json")
    return data


def parse_analysis(text: str) -> ImpactAnalysisSections:
    """Accept only one JSON object with a non-empty summary and string lists."""
    data = _decode_analysis(text)
    summary = data.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        raise LightspeedFailure("invalid_response", "invalid_summary")
    cleaned = {"summary": summary.strip(), **{key: _clean_list(key, data.get(key)) for key in LIST_KEYS}}
    try:
        return ImpactAnalysisSections.model_validate(cleaned)
    except ValidationError as exc:
        raise LightspeedFailure("invalid_response", "schema_validation_failed") from exc


def load_config() -> LightspeedConfig:
    """Validate the configuration; any gap is a configuration error, never a fallback."""
    parsed = urlparse(settings.lightspeed_base_url.strip())
    if parsed.scheme != "https" or not parsed.hostname:
        logger.error("Lightspeed base URL must be an absolute https URL", extra={"event": "lightspeed_config"})
        raise LightspeedFailure("configuration")
    try:
        token = Path(settings.lightspeed_token_path).read_text(encoding="utf-8").strip()
    except OSError as exc:
        logger.error(
            "Lightspeed token file not readable",
            extra={
                "event": "lightspeed_config",
                "token_path": settings.lightspeed_token_path,
                "error": type(exc).__name__,
            },
        )
        raise LightspeedFailure("configuration") from exc
    if not token:
        logger.error("Lightspeed token file is empty", extra={"event": "lightspeed_config"})
        raise LightspeedFailure("configuration")
    verify: ssl.SSLContext | bool = True
    if settings.lightspeed_ca_bundle:
        try:
            verify = ssl.create_default_context(cafile=settings.lightspeed_ca_bundle)
        except (OSError, ssl.SSLError) as exc:
            logger.error(
                "Lightspeed CA bundle not loadable",
                extra={
                    "event": "lightspeed_config",
                    "ca_bundle": settings.lightspeed_ca_bundle,
                    "error": type(exc).__name__,
                },
            )
            raise LightspeedFailure("configuration") from exc
    return LightspeedConfig(
        query_url=parsed.geturl().rstrip("/") + QUERY_PATH,
        token=token,
        verify=verify,
        timeout_seconds=settings.lightspeed_timeout_seconds,
    )


def _classify_status(status_code: int) -> str | None:
    if 200 <= status_code < 300:
        return None
    if status_code in (401, 403) or 300 <= status_code < 400:
        return "configuration"
    if status_code == 413:
        return "context_too_large"
    return "upstream_error"


def _answer_text(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError as exc:
        raise LightspeedFailure("invalid_response", "invalid_envelope_json") from exc
    if not isinstance(body, dict):
        raise LightspeedFailure("invalid_response", "invalid_envelope_type")
    if body.get("truncated") is True:
        raise LightspeedFailure("context_too_large")
    if "response" not in body:
        raise LightspeedFailure("invalid_response", "missing_response")
    answer = body["response"]
    if not isinstance(answer, str):
        raise LightspeedFailure("invalid_response", "invalid_response_type")
    if not answer.strip():
        raise LightspeedFailure("invalid_response", "empty_response")
    return answer


async def _post_query(
    config: LightspeedConfig, prompt: str, transport: httpx.AsyncBaseTransport | None
) -> httpx.Response:
    try:
        # trust_env=False: no proxy or SSL_CERT_FILE from the environment; follow_redirects=False:
        # a redirect would forward the bearer token to another location.
        async with httpx.AsyncClient(
            verify=config.verify,
            timeout=httpx.Timeout(config.timeout_seconds),
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        ) as client:
            return await client.post(
                config.query_url,
                json={"query": prompt},
                headers={"Authorization": f"Bearer {config.token}", "Accept": "application/json"},
            )
    except httpx.TimeoutException as exc:
        raise LightspeedFailure("timeout") from exc
    except httpx.TransportError as exc:
        raise LightspeedFailure("unreachable") from exc


async def analyze(
    payload: dict[str, Any],
    *,
    language: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[ImpactAnalysisSections, int]:
    """Send one analysis request; returns the validated sections and the duration in ms.

    Raises ``ApiError`` with a localized code for every failure class.
    """
    started = time.monotonic()
    outcome = "ok"
    status_code: int | None = None
    diagnostics: dict[str, str] = {}
    try:
        config = load_config()
        prompt = build_prompt(payload, language)
        response = await _post_query(config, prompt, transport)
        status_code = response.status_code
        error_class = _classify_status(status_code)
        if error_class:
            raise LightspeedFailure(error_class)
        return parse_analysis(_answer_text(response)), int((time.monotonic() - started) * 1000)
    except LightspeedFailure as exc:
        outcome = exc.error_class
        diagnostics = exc.diagnostics
        status, code = ERRORS[exc.error_class]
        raise ApiError(status, code) from exc
    except asyncio.CancelledError:
        outcome = "cancelled"
        raise
    finally:
        duration_ms = int((time.monotonic() - started) * 1000)
        log = logger.info if outcome == "ok" else logger.warning
        log(
            "Lightspeed impact analysis query finished",
            extra={
                "event": "lightspeed_query",
                "outcome": outcome,
                "status_code": status_code,
                "duration_ms": duration_ms,
                **diagnostics,
            },
        )
