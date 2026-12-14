"""One direct, non-streaming Chat Completions request per confirmed analysis (ADR 0016)."""

import asyncio
import json
import logging
import ssl
import time
from pathlib import Path
from typing import Any

import httpx
from pydantic import ValidationError

from ..config import settings
from ..i18n import ApiError
from ..schemas.impact_analysis import ImpactAnalysisSections

logger = logging.getLogger(__name__)
PROMPT_DIR = Path(__file__).parent / "llm_prompts"
PROMPTS = {lang: (PROMPT_DIR / f"{lang}.txt").read_text(encoding="utf-8") for lang in ("de", "en")}
RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {"name": "impact_analysis", "strict": True, "schema": ImpactAnalysisSections.model_json_schema()},
}
ERRORS = {
    "configuration": (503, "llm_configuration_error"),
    "context_too_large": (422, "llm_context_too_large"),
    "truncated": (502, "llm_truncated"),
    "timeout": (504, "llm_timeout"),
    "unreachable": (502, "llm_unreachable"),
    "invalid_response": (502, "llm_invalid_response"),
    "upstream_error": (502, "llm_upstream_error"),
}


class LlmFailure(Exception):
    """Only fixed identifiers may reach the logs, never upstream text or credentials."""

    def __init__(self, outcome: str, reason: str) -> None:
        super().__init__(outcome, reason)
        self.outcome = outcome
        self.reason = reason


def _endpoint() -> httpx.URL:
    try:
        url = httpx.URL(settings.llm_base_url.strip())
    except httpx.InvalidURL:
        raise LlmFailure("configuration", "invalid_url") from None
    if url.scheme != "https" or not url.host or url.userinfo or url.query or url.fragment:
        raise LlmFailure("configuration", "invalid_url")
    return url.copy_with(path=url.path.rstrip("/") + "/chat/completions")


def _api_key() -> str:
    try:
        key = Path(settings.llm_api_key_path).read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        raise LlmFailure("configuration", "unreadable_api_key") from None
    if not key or not key.isprintable() or " " in key:
        raise LlmFailure("configuration", "invalid_api_key")
    return key


async def _post_query(
    payload: dict[str, Any], language: str, transport: httpx.AsyncBaseTransport | None
) -> httpx.Response:
    url = _endpoint()
    model = settings.llm_model.strip()
    if not model:
        raise LlmFailure("configuration", "missing_model")
    key = _api_key()
    try:
        verify = ssl.create_default_context(cafile=settings.llm_ca_bundle or None)
    except OSError:
        raise LlmFailure("configuration", "invalid_ca_bundle") from None
    try:
        async with httpx.AsyncClient(
            verify=verify,
            timeout=settings.llm_timeout_seconds,
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        ) as client:
            return await client.post(
                url,
                headers={"Authorization": f"Bearer {key}"},
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": PROMPTS.get(language, PROMPTS["de"])},
                        {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
                    ],
                    "response_format": RESPONSE_FORMAT,
                    "max_tokens": settings.llm_max_tokens,
                    "stream": False,
                },
            )
    except httpx.TimeoutException:
        raise LlmFailure("timeout", "request_timeout") from None
    except httpx.RequestError:
        raise LlmFailure("unreachable", "request_failed") from None


def _parse_response(response: httpx.Response) -> ImpactAnalysisSections:
    if response.is_redirect or response.status_code in (401, 403, 404):
        raise LlmFailure("configuration", "endpoint_or_credentials")
    if response.status_code == 413:
        raise LlmFailure("context_too_large", "payload_too_large")
    if not response.is_success:
        raise LlmFailure("upstream_error", "http_error")
    try:
        body = response.json()
    except ValueError:
        raise LlmFailure("invalid_response", "invalid_envelope_json") from None
    choices = body.get("choices") if isinstance(body, dict) else None
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        raise LlmFailure("invalid_response", "invalid_choices")
    choice = choices[0]
    if choice.get("finish_reason") == "length":
        raise LlmFailure("truncated", "output_limit")
    if choice.get("finish_reason") != "stop":
        raise LlmFailure("invalid_response", "unexpected_finish_reason")
    message = choice.get("message")
    if not isinstance(message, dict) or message.get("refusal") or message.get("tool_calls"):
        raise LlmFailure("invalid_response", "invalid_message")
    content = message.get("content")
    if not isinstance(content, str) or not content.strip():
        raise LlmFailure("invalid_response", "missing_content")
    try:
        return ImpactAnalysisSections.model_validate_json(content, strict=True)
    except ValidationError as exc:
        first = exc.errors(include_input=False, include_context=False, include_url=False)[0]
        reason = "invalid_analysis_json" if first["type"] == "json_invalid" else "schema_validation_failed"
        raise LlmFailure("invalid_response", reason) from None


async def analyze(
    payload: dict[str, Any], *, language: str, transport: httpx.AsyncBaseTransport | None = None
) -> tuple[ImpactAnalysisSections, int]:
    started = time.monotonic()
    outcome = "ok"
    status_code = None
    diagnostics = {}
    try:
        response = await _post_query(payload, language, transport)
        status_code = response.status_code
        return _parse_response(response), int((time.monotonic() - started) * 1000)
    except LlmFailure as exc:
        outcome = exc.outcome
        diagnostics["reason"] = exc.reason
        raise ApiError(*ERRORS[outcome]) from exc
    except asyncio.CancelledError:
        outcome = "cancelled"
        raise
    finally:
        log = logger.info if outcome == "ok" else logger.warning
        log(
            "LLM impact analysis query finished",
            extra={
                "event": "llm_query",
                "outcome": outcome,
                "status_code": status_code,
                "duration_ms": int((time.monotonic() - started) * 1000),
                **diagnostics,
            },
        )
