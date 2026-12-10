"""Provider-independent structured LLM layer for Quantour Phase 5.

Key design choices:
1. Plain `httpx` REST calls rather than heavyweight orchestration frameworks, keeping
   production dependencies minimal and cold starts fast.
2. Strictly server-side credentials (`QUANTOUR_GEMINI_API_KEY`, `QUANTOUR_GROQ_API_KEY`)
   stored with `repr=False` and never leaked to HTTP responses, exceptions, or `web/`.
3. Structured JSON outputs validated immediately against Pydantic v2 schemas.
4. Bounded retries, explicit HTTP 429 rate-limit handling, per-call timeouts, and
   application-level RPM / daily budget tracking to protect free-tier quotas.
5. `MockLLMProvider` and `DisabledLLMProvider` allow deterministic tests and zero-cost
   non-LLM fallback execution when no API key or quota is available.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
import json
import threading
import time
from typing import Any, Generic, Protocol, TypeVar, runtime_checkable

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

TModel = TypeVar("TModel", bound=BaseModel)

DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
DEFAULT_GROQ_MODEL = "llama-3.3-70b-versatile"
DEFAULT_OLLAMA_MODEL = "qwen2.5:7b-instruct"
DEFAULT_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_GROQ_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434"


class LLMUsage(BaseModel):
    """Optional token accounting returned by external providers."""

    model_config = ConfigDict(extra="forbid")

    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None


class LLMMessage(BaseModel):
    """Normalized chat message representation."""

    model_config = ConfigDict(extra="forbid")

    role: str = Field(pattern="^(system|user|assistant)$")
    content: str = Field(min_length=1)


class LLMStructuredResult(BaseModel, Generic[TModel]):
    """Validated structured response wrapper with latency and usage telemetry."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    parsed: TModel
    raw_text: str
    provider: str
    model: str
    latency_ms: float
    usage: LLMUsage = Field(default_factory=LLMUsage)
    retries: int = 0


class LLMError(RuntimeError):
    """Base error for provider-independent LLM failures (never leaks secrets)."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "LLM_ERROR",
        provider: str = "unknown",
        retryable: bool = False,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.provider = provider
        self.retryable = retryable
        self.status_code = status_code


class LLMProviderUnavailableError(LLMError):
    """Raised when an LLM provider is disabled, unconfigured, or unreachable."""

    def __init__(
        self,
        message: str,
        *,
        provider: str = "disabled",
        code: str = "LLM_PROVIDER_UNAVAILABLE",
        status_code: int | None = None,
    ) -> None:
        super().__init__(
            message,
            code=code,
            provider=provider,
            retryable=False,
            status_code=status_code,
        )


class LLMTimeoutError(LLMError):
    """Raised when an LLM call exceeds the configured timeout budget."""

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        timeout_seconds: float,
    ) -> None:
        super().__init__(
            message,
            code="LLM_TIMEOUT",
            provider=provider,
            retryable=True,
            status_code=504,
        )
        self.timeout_seconds = timeout_seconds


class LLMRateLimitError(LLMError):
    """Raised when provider HTTP 429 or application budget limits are hit."""

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        retry_after_seconds: float | None = None,
        code: str = "LLM_RATE_LIMITED",
    ) -> None:
        super().__init__(
            message,
            code=code,
            provider=provider,
            retryable=True,
            status_code=429,
        )
        self.retry_after_seconds = retry_after_seconds


class LLMOutputValidationError(LLMError):
    """Raised when an LLM returns invalid JSON or fails Pydantic schema validation."""

    def __init__(self, message: str, *, provider: str, raw_preview: str = "") -> None:
        super().__init__(
            message,
            code="LLM_OUTPUT_VALIDATION_ERROR",
            provider=provider,
            retryable=False,
            status_code=502,
        )
        self.raw_preview = raw_preview[:300]


@dataclass(frozen=True)
class LLMConfig:
    """Safe provider configuration keeping secrets excluded from repr/dicts."""

    provider: str = "auto"
    model: str | None = None
    api_key: str | None = field(default=None, repr=False)
    base_url: str | None = None
    timeout_seconds: float = 15.0
    max_retries: int = 2
    temperature: float = 0.0
    max_output_tokens: int = 900

    def safe_metadata(self) -> dict[str, Any]:
        """Return non-secret configuration metadata safe for logs or UI telemetry."""
        return {
            "provider": self.provider,
            "model": self.model,
            "has_api_key": bool(self.api_key),
            "timeout_seconds": self.timeout_seconds,
            "max_retries": self.max_retries,
            "temperature": self.temperature,
            "max_output_tokens": self.max_output_tokens,
        }


@runtime_checkable
class LLMProvider(Protocol):
    """Protocol implemented by every structured LLM provider."""

    provider_name: str
    model_name: str
    is_external: bool

    def is_available(self) -> bool: ...

    def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[TModel],
        timeout_seconds: float | None = None,
    ) -> LLMStructuredResult[TModel]: ...


class AnalystBudgetTracker:
    """Thread-safe RPM and daily external-LLM call budget limiter."""

    def __init__(
        self,
        *,
        max_requests_per_minute: int = 20,
        max_daily_external_calls: int = 100,
    ) -> None:
        self.max_requests_per_minute = max(1, int(max_requests_per_minute))
        self.max_daily_external_calls = max(0, int(max_daily_external_calls))
        self._lock = threading.Lock()
        self._request_times: deque[float] = deque()
        self._budget_day: date = datetime.now(timezone.utc).date()
        self._daily_external_calls: int = 0

    def _roll_day_and_prune(self, now_mono: float) -> None:
        today = datetime.now(timezone.utc).date()
        if today != self._budget_day:
            self._budget_day = today
            self._daily_external_calls = 0
        cutoff = now_mono - 60.0
        while self._request_times and self._request_times[0] < cutoff:
            self._request_times.popleft()

    def check_request_rate(self) -> tuple[bool, int]:
        """Check and consume one API request slot within the 60-second sliding window."""
        now_mono = time.monotonic()
        with self._lock:
            self._roll_day_and_prune(now_mono)
            if len(self._request_times) >= self.max_requests_per_minute:
                return False, 0
            self._request_times.append(now_mono)
            remaining = max(0, self.max_requests_per_minute - len(self._request_times))
            return True, remaining

    def check_and_reserve_external_call(self) -> tuple[bool, int]:
        """Check and reserve one external LLM call against the daily cap."""
        now_mono = time.monotonic()
        with self._lock:
            self._roll_day_and_prune(now_mono)
            if self._daily_external_calls >= self.max_daily_external_calls:
                return False, 0
            self._daily_external_calls += 1
            remaining = max(0, self.max_daily_external_calls - self._daily_external_calls)
            return True, remaining

    def snapshot(self) -> dict[str, Any]:
        """Return safe read-only budget counters for status endpoints/diagnostics."""
        now_mono = time.monotonic()
        with self._lock:
            self._roll_day_and_prune(now_mono)
            return {
                "rate_limit_rpm": self.max_requests_per_minute,
                "rpm_used_last_60s": len(self._request_times),
                "rpm_remaining": max(0, self.max_requests_per_minute - len(self._request_times)),
                "daily_llm_budget": self.max_daily_external_calls,
                "daily_llm_calls_used": self._daily_external_calls,
                "daily_llm_calls_remaining": max(
                    0, self.max_daily_external_calls - self._daily_external_calls
                ),
            }


def _extract_retry_after_seconds(headers: httpx.Headers | None) -> float | None:
    if not headers:
        return None
    raw = headers.get("retry-after") or headers.get("Retry-After")
    if not raw:
        return None
    try:
        val = float(raw)
        return max(0.0, val)
    except ValueError:
        return None


def _strip_json_fences(raw_text: str) -> str:
    text = raw_text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def _inline_and_sanitize_schema(
    schema: dict[str, Any],
    *,
    strip_additional_properties: bool = True,
) -> dict[str, Any]:
    """Resolve `$defs` references and clean JSON schema keywords for Gemini/Groq compatibility."""
    defs = dict(schema.get("$defs") or schema.get("definitions") or {})

    def _walk(node: Any, depth: int = 0) -> Any:
        if depth > 16:
            return {"type": "string"}
        if isinstance(node, list):
            return [_walk(item, depth + 1) for item in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            ref = str(node["$ref"])
            ref_name = ref.rsplit("/", 1)[-1]
            target = defs.get(ref_name, {"type": "object"})
            merged = dict(target)
            for k, v in node.items():
                if k != "$ref":
                    merged.setdefault(k, v)
            return _walk(merged, depth + 1)

        out: dict[str, Any] = {}
        for k, v in node.items():
            if k in {"$defs", "definitions", "$schema", "title", "default", "examples"}:
                continue
            if strip_additional_properties and k == "additionalProperties" and v is False:
                continue
            out[k] = _walk(v, depth + 1)
        return out

    cleaned = _walk(schema, 0)
    return cleaned if isinstance(cleaned, dict) else {"type": "object"}


class DisabledLLMProvider:
    """Sentinel provider enforcing deterministic non-LLM execution."""

    provider_name = "disabled"
    model_name = "deterministic-fallback"
    is_external = False

    def __init__(self, reason: str = "No external LLM API key configured.") -> None:
        self.reason = reason

    def is_available(self) -> bool:
        return False

    def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[TModel],
        timeout_seconds: float | None = None,
    ) -> LLMStructuredResult[TModel]:
        raise LLMProviderUnavailableError(self.reason, provider=self.provider_name)


class MockLLMProvider:
    """Deterministic in-process mock LLM provider for repeatable testing and offline demos."""

    provider_name = "mock"
    is_external = False

    def __init__(
        self,
        *,
        model_name: str = "quantour-mock-v1",
        queued_responses: list[BaseModel | dict[str, Any] | str | Exception] | None = None,
        schema_handlers: dict[
            str,
            BaseModel
            | dict[str, Any]
            | str
            | Exception
            | Callable[[str, str, type[BaseModel]], BaseModel | dict[str, Any] | str | Exception],
        ]
        | None = None,
        simulated_latency_ms: float = 2.0,
        available: bool = True,
    ) -> None:
        self.model_name = model_name
        self._queue: deque[Any] = deque(queued_responses or [])
        self._schema_handlers = dict(schema_handlers or {})
        self.simulated_latency_ms = float(simulated_latency_ms)
        self._available = bool(available)
        self.calls: list[dict[str, Any]] = []

    def is_available(self) -> bool:
        return self._available

    def enqueue(self, item: BaseModel | dict[str, Any] | str | Exception) -> None:
        """Append a canned response or simulated failure to the FIFO queue."""
        self._queue.append(item)

    def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[TModel],
        timeout_seconds: float | None = None,
    ) -> LLMStructuredResult[TModel]:
        started = time.perf_counter()
        self.calls.append(
            {
                "schema_name": response_model.__name__,
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
                "timeout_seconds": timeout_seconds,
            }
        )
        if not self._available:
            raise LLMProviderUnavailableError(
                "MockLLMProvider is marked unavailable.", provider=self.provider_name
            )

        candidate: Any = None
        if self._queue:
            candidate = self._queue.popleft()
        elif response_model.__name__ in self._schema_handlers:
            handler = self._schema_handlers[response_model.__name__]
            candidate = (
                handler(system_prompt, user_prompt, response_model)
                if callable(handler)
                else handler
            )
        else:
            raise LLMProviderUnavailableError(
                f"No mock handler registered for schema '{response_model.__name__}'.",
                provider=self.provider_name,
            )

        if isinstance(candidate, Exception):
            raise candidate

        if isinstance(candidate, response_model):
            parsed = candidate
            raw_text = parsed.model_dump_json()
        elif isinstance(candidate, BaseModel):
            raw_text = candidate.model_dump_json()
            try:
                parsed = response_model.model_validate_json(raw_text)
            except ValidationError as exc:
                raise LLMOutputValidationError(
                    f"Mock output failed schema validation for {response_model.__name__}: {exc}",
                    provider=self.provider_name,
                    raw_preview=raw_text,
                ) from exc
        elif isinstance(candidate, dict):
            raw_text = json.dumps(candidate)
            try:
                parsed = response_model.model_validate(candidate)
            except ValidationError as exc:
                raise LLMOutputValidationError(
                    f"Mock dict failed schema validation for {response_model.__name__}: {exc}",
                    provider=self.provider_name,
                    raw_preview=raw_text,
                ) from exc
        elif isinstance(candidate, str):
            raw_text = _strip_json_fences(candidate)
            try:
                parsed = response_model.model_validate_json(raw_text)
            except (ValidationError, ValueError) as exc:
                raise LLMOutputValidationError(
                    f"Mock string failed JSON validation for {response_model.__name__}: {exc}",
                    provider=self.provider_name,
                    raw_preview=raw_text,
                ) from exc
        else:
            raise LLMOutputValidationError(
                f"Unsupported mock payload type {type(candidate).__name__}.",
                provider=self.provider_name,
            )

        elapsed_ms = max(self.simulated_latency_ms, (time.perf_counter() - started) * 1000.0)
        prompt_tokens = max(1, (len(system_prompt) + len(user_prompt)) // 4)
        completion_tokens = max(1, len(raw_text) // 4)
        return LLMStructuredResult(
            parsed=parsed,
            raw_text=raw_text,
            provider=self.provider_name,
            model=self.model_name,
            latency_ms=round(elapsed_ms, 2),
            usage=LLMUsage(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=prompt_tokens + completion_tokens,
            ),
            retries=0,
        )


class _BaseHttpLLMProvider:
    """Shared bounded-retry REST client helper for Gemini and Groq."""

    provider_name: str = "http"
    is_external: bool = True

    def __init__(
        self,
        *,
        model_name: str,
        api_key: str | None,
        base_url: str,
        timeout_seconds: float = 15.0,
        max_retries: int = 2,
        temperature: float = 0.0,
        max_output_tokens: int = 900,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.model_name = model_name
        self._api_key = (api_key or "").strip() or None
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = max(0.5, float(timeout_seconds))
        self.max_retries = max(0, int(max_retries))
        self.temperature = float(temperature)
        self.max_output_tokens = int(max_output_tokens)
        self._transport = transport

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(provider={self.provider_name!r}, "
            f"model={self.model_name!r}, configured={self.is_available()})"
        )

    def is_available(self) -> bool:
        return bool(self._api_key)

    def _require_key(self) -> str:
        if not self._api_key:
            raise LLMProviderUnavailableError(
                f"{self.provider_name.capitalize()} API key is not configured on the server.",
                provider=self.provider_name,
            )
        return self._api_key

    def _post_with_retries(
        self,
        *,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
        timeout_seconds: float | None,
    ) -> tuple[dict[str, Any], int]:
        eff_timeout = max(0.5, float(timeout_seconds or self.timeout_seconds))
        last_exc: Exception | None = None
        retries_used = 0

        with httpx.Client(timeout=eff_timeout, transport=self._transport) as client:
            for attempt in range(self.max_retries + 1):
                try:
                    resp = client.post(url, headers=headers, json=payload)
                except httpx.TimeoutException as exc:
                    last_exc = LLMTimeoutError(
                        f"{self.provider_name.capitalize()} request timed out after {eff_timeout:.1f}s.",
                        provider=self.provider_name,
                        timeout_seconds=eff_timeout,
                    )
                    last_exc.__cause__ = exc
                    if attempt < self.max_retries:
                        retries_used += 1
                        time.sleep(min(0.4 * (attempt + 1), 1.5))
                        continue
                    raise last_exc from exc
                except httpx.HTTPError as exc:
                    last_exc = LLMProviderUnavailableError(
                        f"{self.provider_name.capitalize()} transport failure: {type(exc).__name__}",
                        provider=self.provider_name,
                    )
                    if attempt < self.max_retries:
                        retries_used += 1
                        time.sleep(min(0.4 * (attempt + 1), 1.5))
                        continue
                    raise last_exc from exc

                if resp.status_code == 429:
                    retry_after = _extract_retry_after_seconds(resp.headers)
                    err = LLMRateLimitError(
                        f"{self.provider_name.capitalize()} rate limit exceeded (HTTP 429).",
                        provider=self.provider_name,
                        retry_after_seconds=retry_after,
                    )
                    if attempt < self.max_retries:
                        retries_used += 1
                        delay = retry_after if retry_after is not None else 0.5 * (attempt + 1)
                        time.sleep(min(max(0.1, delay), 2.0))
                        continue
                    raise err

                if resp.status_code in {500, 502, 503, 504}:
                    err = LLMProviderUnavailableError(
                        f"{self.provider_name.capitalize()} service error (HTTP {resp.status_code}).",
                        provider=self.provider_name,
                        status_code=resp.status_code,
                    )
                    if attempt < self.max_retries:
                        retries_used += 1
                        time.sleep(min(0.4 * (attempt + 1), 1.5))
                        continue
                    raise err

                if resp.status_code >= 400:
                    detail = ""
                    try:
                        err_json = resp.json()
                        detail = (
                            err_json.get("error", {}).get("message", "")
                            if isinstance(err_json, dict)
                            else ""
                        )
                    except ValueError:
                        detail = resp.text[:200]
                    raise LLMError(
                        f"{self.provider_name.capitalize()} rejected request (HTTP {resp.status_code}): {detail or 'bad request'}",
                        code="LLM_HTTP_ERROR",
                        provider=self.provider_name,
                        retryable=False,
                        status_code=resp.status_code,
                    )

                try:
                    data = resp.json()
                except ValueError as exc:
                    raise LLMOutputValidationError(
                        f"{self.provider_name.capitalize()} returned non-JSON HTTP body.",
                        provider=self.provider_name,
                        raw_preview=resp.text[:200],
                    ) from exc

                if not isinstance(data, dict):
                    raise LLMOutputValidationError(
                        f"{self.provider_name.capitalize()} returned unexpected JSON type {type(data).__name__}.",
                        provider=self.provider_name,
                    )
                return data, retries_used

        assert last_exc is not None
        raise last_exc


class GeminiProvider(_BaseHttpLLMProvider):
    """Google Gemini Developer API provider using JSON Schema structured outputs."""

    provider_name = "gemini"

    def __init__(
        self,
        *,
        model_name: str | None = None,
        api_key: str | None = None,
        base_url: str = DEFAULT_GEMINI_BASE_URL,
        timeout_seconds: float = 15.0,
        max_retries: int = 2,
        temperature: float = 0.0,
        max_output_tokens: int = 900,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        super().__init__(
            model_name=(model_name or DEFAULT_GEMINI_MODEL).strip(),
            api_key=api_key,
            base_url=base_url,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            transport=transport,
        )

    def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[TModel],
        timeout_seconds: float | None = None,
    ) -> LLMStructuredResult[TModel]:
        api_key = self._require_key()
        started = time.perf_counter()
        url = f"{self.base_url}/models/{self.model_name}:generateContent"
        schema = _inline_and_sanitize_schema(response_model.model_json_schema())
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": self.temperature,
                "maxOutputTokens": self.max_output_tokens,
                "responseMimeType": "application/json",
                "responseJsonSchema": schema,
            },
        }
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        }
        data, retries = self._post_with_retries(
            url=url, headers=headers, payload=payload, timeout_seconds=timeout_seconds
        )

        candidates = data.get("candidates") or []
        if not candidates or not isinstance(candidates[0], dict):
            raise LLMOutputValidationError(
                "Gemini response contained no candidates.",
                provider=self.provider_name,
                raw_preview=json.dumps(data)[:250],
            )
        parts = ((candidates[0].get("content") or {}).get("parts")) or []
        raw_text = "".join(
            str(p.get("text", "")) for p in parts if isinstance(p, dict)
        ).strip()
        clean_json = _strip_json_fences(raw_text)
        try:
            parsed = response_model.model_validate_json(clean_json)
        except (ValidationError, ValueError) as exc:
            raise LLMOutputValidationError(
                f"Gemini output failed Pydantic validation for {response_model.__name__}: {exc}",
                provider=self.provider_name,
                raw_preview=clean_json,
            ) from exc

        usage_meta = data.get("usageMetadata") or {}
        usage = LLMUsage(
            prompt_tokens=usage_meta.get("promptTokenCount"),
            completion_tokens=usage_meta.get("candidatesTokenCount"),
            total_tokens=usage_meta.get("totalTokenCount"),
        )
        return LLMStructuredResult(
            parsed=parsed,
            raw_text=clean_json,
            provider=self.provider_name,
            model=self.model_name,
            latency_ms=round((time.perf_counter() - started) * 1000.0, 2),
            usage=usage,
            retries=retries,
        )


class GroqProvider(_BaseHttpLLMProvider):
    """Groq OpenAI-compatible chat provider with schema fallback and 429 handling."""

    provider_name = "groq"

    def __init__(
        self,
        *,
        model_name: str | None = None,
        api_key: str | None = None,
        base_url: str = DEFAULT_GROQ_BASE_URL,
        timeout_seconds: float = 15.0,
        max_retries: int = 2,
        temperature: float = 0.0,
        max_output_tokens: int = 900,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        super().__init__(
            model_name=(model_name or DEFAULT_GROQ_MODEL).strip(),
            api_key=api_key,
            base_url=base_url,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            transport=transport,
        )

    def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[TModel],
        timeout_seconds: float | None = None,
    ) -> LLMStructuredResult[TModel]:
        api_key = self._require_key()
        started = time.perf_counter()
        url = f"{self.base_url}/chat/completions"
        schema = _inline_and_sanitize_schema(
            response_model.model_json_schema(), strip_additional_properties=False
        )
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        }
        base_payload: dict[str, Any] = {
            "model": self.model_name,
            "temperature": self.temperature,
            "max_tokens": self.max_output_tokens,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        schema_payload = {
            **base_payload,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": response_model.__name__,
                    "strict": False,
                    "schema": schema,
                },
            },
        }
        try:
            data, retries = self._post_with_retries(
                url=url,
                headers=headers,
                payload=schema_payload,
                timeout_seconds=timeout_seconds,
            )
        except LLMError as exc:
            # Some Groq open-weights models only support `json_object` rather than `json_schema`.
            if exc.status_code == 400 and "response_format" in exc.message.lower():
                json_hint = json.dumps(schema, separators=(",", ":"))
                fallback_payload = {
                    **base_payload,
                    "messages": [
                        {
                            "role": "system",
                            "content": f"{system_prompt}\nReturn valid JSON matching schema: {json_hint}",
                        },
                        {"role": "user", "content": user_prompt},
                    ],
                    "response_format": {"type": "json_object"},
                }
                data, retries = self._post_with_retries(
                    url=url,
                    headers=headers,
                    payload=fallback_payload,
                    timeout_seconds=timeout_seconds,
                )
            else:
                raise

        choices = data.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            raise LLMOutputValidationError(
                "Groq response contained no choices.",
                provider=self.provider_name,
                raw_preview=json.dumps(data)[:250],
            )
        message = choices[0].get("message") or {}
        raw_text = str(message.get("content") or "").strip()
        clean_json = _strip_json_fences(raw_text)
        try:
            parsed = response_model.model_validate_json(clean_json)
        except (ValidationError, ValueError) as exc:
            raise LLMOutputValidationError(
                f"Groq output failed Pydantic validation for {response_model.__name__}: {exc}",
                provider=self.provider_name,
                raw_preview=clean_json,
            ) from exc

        usage_meta = data.get("usage") or {}
        usage = LLMUsage(
            prompt_tokens=usage_meta.get("prompt_tokens"),
            completion_tokens=usage_meta.get("completion_tokens"),
            total_tokens=usage_meta.get("total_tokens"),
        )
        return LLMStructuredResult(
            parsed=parsed,
            raw_text=clean_json,
            provider=self.provider_name,
            model=self.model_name,
            latency_ms=round((time.perf_counter() - started) * 1000.0, 2),
            usage=usage,
            retries=retries,
        )


class OllamaProvider:
    """Optional local Ollama chat provider (runs only on user-configured local endpoint)."""

    provider_name = "ollama"
    is_external = False

    def __init__(
        self,
        *,
        model_name: str | None = None,
        base_url: str = DEFAULT_OLLAMA_BASE_URL,
        timeout_seconds: float = 30.0,
        max_retries: int = 1,
        temperature: float = 0.0,
        max_output_tokens: int = 900,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.model_name = (model_name or DEFAULT_OLLAMA_MODEL).strip()
        self.base_url = (base_url or DEFAULT_OLLAMA_BASE_URL).rstrip("/")
        self.timeout_seconds = max(0.5, float(timeout_seconds))
        self.max_retries = max(0, int(max_retries))
        self.temperature = float(temperature)
        self.max_output_tokens = int(max_output_tokens)
        self._transport = transport

    def __repr__(self) -> str:
        return f"OllamaProvider(model={self.model_name!r}, base_url={self.base_url!r})"

    def is_available(self) -> bool:
        return bool(self.base_url)

    def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_model: type[TModel],
        timeout_seconds: float | None = None,
    ) -> LLMStructuredResult[TModel]:
        started = time.perf_counter()
        url = f"{self.base_url}/api/chat"
        schema = _inline_and_sanitize_schema(response_model.model_json_schema())
        payload = {
            "model": self.model_name,
            "stream": False,
            "format": schema,
            "options": {"temperature": self.temperature, "num_predict": self.max_output_tokens},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        eff_timeout = max(0.5, float(timeout_seconds or self.timeout_seconds))
        last_exc: Exception | None = None
        retries = 0
        data: dict[str, Any] = {}
        with httpx.Client(timeout=eff_timeout, transport=self._transport) as client:
            for attempt in range(self.max_retries + 1):
                try:
                    resp = client.post(url, json=payload)
                    if resp.status_code >= 400:
                        raise LLMProviderUnavailableError(
                            f"Ollama returned HTTP {resp.status_code}.",
                            provider=self.provider_name,
                            status_code=resp.status_code,
                        )
                    try:
                        data = resp.json()
                    except ValueError as exc:
                        raise LLMOutputValidationError(
                            "Ollama returned invalid JSON response.",
                            provider=self.provider_name,
                            raw_preview=resp.text[:400],
                        ) from exc
                    break
                except httpx.TimeoutException as exc:
                    last_exc = LLMTimeoutError(
                        f"Ollama timed out after {eff_timeout:.1f}s.",
                        provider=self.provider_name,
                        timeout_seconds=eff_timeout,
                    )
                    if attempt < self.max_retries:
                        retries += 1
                        continue
                    raise last_exc from exc
                except httpx.HTTPError as exc:
                    last_exc = LLMProviderUnavailableError(
                        f"Ollama endpoint unreachable at {self.base_url} ({type(exc).__name__}).",
                        provider=self.provider_name,
                    )
                    if attempt < self.max_retries:
                        retries += 1
                        continue
                    raise last_exc from exc

        msg = (data.get("message") or {}).get("content") or ""
        clean_json = _strip_json_fences(str(msg))
        try:
            parsed = response_model.model_validate_json(clean_json)
        except ValidationError as exc:
            raise LLMOutputValidationError(
                f"Ollama output failed schema validation for {response_model.__name__}.",
                provider=self.provider_name,
                raw_preview=clean_json,
            ) from exc

        return LLMStructuredResult(
            parsed=parsed,
            raw_text=clean_json,
            provider=self.provider_name,
            model=self.model_name,
            latency_ms=round((time.perf_counter() - started) * 1000.0, 2),
            usage=LLMUsage(),
            retries=retries,
        )


def build_llm_provider(
    *,
    provider: str = "auto",
    model: str | None = None,
    gemini_api_key: str | None = None,
    groq_api_key: str | None = None,
    gemini_base_url: str = DEFAULT_GEMINI_BASE_URL,
    groq_base_url: str = DEFAULT_GROQ_BASE_URL,
    ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL,
    timeout_seconds: float = 15.0,
    max_retries: int = 2,
    temperature: float = 0.0,
    max_output_tokens: int = 900,
    mock_provider: MockLLMProvider | None = None,
) -> LLMProvider:
    """Resolve an `LLMProvider` instance without raising when keys are absent in auto mode."""
    selected = (provider or "auto").strip().lower()

    if selected == "mock":
        if mock_provider is not None:
            return mock_provider
        return MockLLMProvider(model_name=model or "quantour-mock-v1")

    if selected == "disabled":
        return DisabledLLMProvider("External LLM explicitly disabled (QUANTOUR_LLM_PROVIDER=disabled).")

    if selected == "gemini":
        return GeminiProvider(
            model_name=model,
            api_key=gemini_api_key,
            base_url=gemini_base_url,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
        )

    if selected == "groq":
        return GroqProvider(
            model_name=model,
            api_key=groq_api_key,
            base_url=groq_base_url,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
        )

    if selected == "ollama":
        return OllamaProvider(
            model_name=model,
            base_url=ollama_base_url,
            timeout_seconds=max(timeout_seconds, 20.0),
            max_retries=min(max_retries, 1),
            temperature=temperature,
            max_output_tokens=max_output_tokens,
        )

    if selected == "auto":
        if gemini_api_key and gemini_api_key.strip():
            return GeminiProvider(
                model_name=model,
                api_key=gemini_api_key,
                base_url=gemini_base_url,
                timeout_seconds=timeout_seconds,
                max_retries=max_retries,
                temperature=temperature,
                max_output_tokens=max_output_tokens,
            )
        if groq_api_key and groq_api_key.strip():
            return GroqProvider(
                model_name=model,
                api_key=groq_api_key,
                base_url=groq_base_url,
                timeout_seconds=timeout_seconds,
                max_retries=max_retries,
                temperature=temperature,
                max_output_tokens=max_output_tokens,
            )
        return DisabledLLMProvider(
            "No QUANTOUR_GEMINI_API_KEY or QUANTOUR_GROQ_API_KEY configured; using deterministic fallback."
        )

    raise ValueError(
        f"Unsupported LLM provider '{provider}'. Expected auto, disabled, mock, gemini, groq, or ollama."
    )


class _PingSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ok: bool


def probe_llm_provider_connection(provider: LLMProvider) -> dict[str, Any]:
    """Run a tiny read-only structured ping against a configured LLM provider."""
    if not provider.is_available():
        return {
            "ok": False,
            "provider": provider.provider_name,
            "model": provider.model_name,
            "message": f"Provider '{provider.provider_name}' is disabled or missing credentials.",
        }
    try:
        res = provider.generate_structured(
            system_prompt="Return compact JSON matching the schema.",
            user_prompt='Return {"ok": true}.',
            response_model=_PingSchema,
            timeout_seconds=12.0,
        )
        return {
            "ok": bool(res.parsed.ok),
            "provider": res.provider,
            "model": res.model,
            "latency_ms": res.latency_ms,
            "message": f"Connected cleanly to {res.provider} ({res.model}).",
        }
    except Exception as exc:
        return {
            "ok": False,
            "provider": provider.provider_name,
            "model": provider.model_name,
            "message": f"{type(exc).__name__}: {exc}",
        }


__all__ = [
    "AnalystBudgetTracker",
    "DEFAULT_GEMINI_BASE_URL",
    "DEFAULT_GEMINI_MODEL",
    "DEFAULT_GROQ_BASE_URL",
    "DEFAULT_GROQ_MODEL",
    "DEFAULT_OLLAMA_BASE_URL",
    "DEFAULT_OLLAMA_MODEL",
    "OllamaProvider",
    "probe_llm_provider_connection",
    "DisabledLLMProvider",
    "GeminiProvider",
    "GroqProvider",
    "LLMConfig",
    "LLMError",
    "LLMMessage",
    "LLMOutputValidationError",
    "LLMProvider",
    "LLMProviderUnavailableError",
    "LLMRateLimitError",
    "LLMStructuredResult",
    "LLMTimeoutError",
    "LLMUsage",
    "MockLLMProvider",
    "build_llm_provider",
]
