"""LLM providers behind one protocol: `gemini`, `anthropic` (optional dependency) and a deterministic `fake`.

Every provider call goes through one process-wide rate limiter (LLM_RPM), a per-attempt timeout
(LLM_TIMEOUT_S) and retry with backoff on 429 / 5xx / network errors. `get_llm(cache=True)` adds an
on-disk response cache keyed by (provider, model, prompt hash); the eval harness uses it.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import random
import re
import time
from collections import deque
from collections.abc import AsyncIterator, Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

import structlog
from tenacity import AsyncRetrying, retry_if_exception_type, stop_after_attempt, wait_random_exponential

from niyam.config import get_settings

log = structlog.get_logger(__name__)

# Defaults, chosen 2026-12-03 from the provider docs and a small live comparison (see generation/README.md).
DEFAULT_MODELS = {"gemini": "gemini-3.5-flash-lite", "anthropic": "claude-opus-5-5", "fake": "fake-1"}


class LLMError(Exception):
    """The model answered, but not usably (e.g. a refusal)."""


class LLMUnavailable(LLMError):
    """No usable answer could be obtained: missing key, quota, timeout, or retries exhausted."""


class _Retryable(Exception):
    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


@dataclass(slots=True)
class LLMResponse:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""
    cached: bool = False


@runtime_checkable
class LLM(Protocol):
    provider: str
    model: str

    @property
    def available(self) -> bool: ...

    async def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        json_schema: dict[str, Any] | None = None,
        temperature: float = 0.0,
        max_output_tokens: int = 2048,
    ) -> LLMResponse: ...

    def stream(
        self,
        prompt: str,
        *,
        system: str | None = None,
        json_schema: dict[str, Any] | None = None,
        temperature: float = 0.0,
        max_output_tokens: int = 2048,
    ) -> AsyncIterator[str | LLMResponse]: ...


# ---- rate limiting ----------------------------------------------------------------------------
class RateLimiter:
    """Sliding window: at most `rpm` acquisitions in any 60 s. Safe on one event loop (no awaits
    between the check and the append)."""

    def __init__(self, rpm: int, window_s: float = 60.0) -> None:
        self.rpm = max(1, int(rpm))
        self.window_s = window_s
        self._stamps: deque[float] = deque()

    async def acquire(self) -> float:
        """Wait for a slot; returns the seconds waited."""
        waited = 0.0
        while True:
            now = time.monotonic()
            while self._stamps and now - self._stamps[0] >= self.window_s:
                self._stamps.popleft()
            if len(self._stamps) < self.rpm:
                self._stamps.append(now)
                return waited
            delay = self.window_s - (now - self._stamps[0]) + 0.01
            waited += delay
            await asyncio.sleep(delay)


_limiter: RateLimiter | None = None


def get_rate_limiter() -> RateLimiter:
    """The one limiter every provider call passes through."""
    global _limiter
    rpm = get_settings().llm_rpm
    if _limiter is None or _limiter.rpm != max(1, rpm):
        _limiter = RateLimiter(rpm)
    return _limiter


# ---- on-disk cache ----------------------------------------------------------------------------
class DiskCache:
    def __init__(self, directory: Path | None = None) -> None:
        self.dir = Path(directory) if directory else get_settings().cache_dir / "llm"

    @staticmethod
    def key(provider: str, model: str, payload: dict[str, Any]) -> str:
        blob = json.dumps(
            {"provider": provider, "model": model, **payload}, sort_keys=True, ensure_ascii=False
        )
        return hashlib.sha256(blob.encode()).hexdigest()

    def _path(self, key: str) -> Path:
        return self.dir / key[:2] / f"{key}.json"

    def get(self, key: str) -> LLMResponse | None:
        try:
            data = json.loads(self._path(key).read_text())
        except (OSError, ValueError):
            return None
        return LLMResponse(
            text=data["text"],
            input_tokens=data.get("input_tokens", 0),
            output_tokens=data.get("output_tokens", 0),
            model=data.get("model", ""),
            cached=True,
        )

    def put(self, key: str, response: LLMResponse) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{random.randrange(1 << 30)}.tmp")
        payload = asdict(response) | {"cached": False}
        tmp.write_text(json.dumps(payload, ensure_ascii=False))
        tmp.replace(path)


# ---- base class -------------------------------------------------------------------------------
class BaseLLM:
    provider = "base"

    def __init__(self, model: str, *, cache: DiskCache | None = None, max_attempts: int = 4) -> None:
        self.model = model
        self._cache = cache
        self._max_attempts = max_attempts

    @property
    def available(self) -> bool:
        return True

    # providers implement these two; they raise _Retryable for transient failures
    async def _complete_once(
        self, prompt, system, json_schema, temperature, max_output_tokens
    ) -> LLMResponse:
        raise NotImplementedError

    def _stream_once(
        self, prompt, system, json_schema, temperature, max_output_tokens
    ) -> AsyncIterator[str | LLMResponse]:
        raise NotImplementedError

    def _retrying(self) -> AsyncRetrying:
        return AsyncRetrying(
            retry=retry_if_exception_type(_Retryable),
            stop=stop_after_attempt(self._max_attempts),
            wait=_wait_honouring_retry_after,
            reraise=True,
        )

    async def complete(
        self,
        prompt: str,
        *,
        system: str | None = None,
        json_schema: dict[str, Any] | None = None,
        temperature: float = 0.0,
        max_output_tokens: int = 2048,
    ) -> LLMResponse:
        key = None
        if self._cache is not None:
            key = DiskCache.key(
                self.provider,
                self.model,
                {
                    "prompt": prompt,
                    "system": system,
                    "schema": json_schema,
                    "temperature": temperature,
                    "max_output_tokens": max_output_tokens,
                },
            )
            hit = self._cache.get(key)
            if hit is not None:
                return hit
        if not self.available:
            raise LLMUnavailable(f"{self.provider}: no API key configured")
        timeout = get_settings().llm_timeout_s
        try:
            async for attempt in self._retrying():
                with attempt:
                    await get_rate_limiter().acquire()
                    try:
                        async with asyncio.timeout(timeout):
                            response = await self._complete_once(
                                prompt, system, json_schema, temperature, max_output_tokens
                            )
                    except TimeoutError as exc:
                        raise _Retryable(f"timed out after {timeout:.0f}s") from exc
        except _Retryable as exc:
            raise LLMUnavailable(f"{self.provider}: {exc}") from exc
        if self._cache is not None and key is not None:
            self._cache.put(key, response)
        return response

    async def stream(
        self,
        prompt: str,
        *,
        system: str | None = None,
        json_schema: dict[str, Any] | None = None,
        temperature: float = 0.0,
        max_output_tokens: int = 2048,
    ) -> AsyncIterator[str | LLMResponse]:
        """Yield text deltas, then one final LLMResponse. Retries only before the first delta."""
        if not self.available:
            raise LLMUnavailable(f"{self.provider}: no API key configured")
        timeout = get_settings().llm_timeout_s
        for attempt in range(1, self._max_attempts + 1):
            started = False
            await get_rate_limiter().acquire()
            try:
                async with asyncio.timeout(timeout):
                    async for item in self._stream_once(
                        prompt, system, json_schema, temperature, max_output_tokens
                    ):
                        started = True
                        yield item
                return
            except (TimeoutError, _Retryable) as exc:
                reason = f"timed out after {timeout:.0f}s" if isinstance(exc, TimeoutError) else str(exc)
                if started or attempt == self._max_attempts:
                    raise LLMUnavailable(f"{self.provider}: {reason}") from exc
                delay = min(30.0, 2.0 ** (attempt - 1)) * random.uniform(0.5, 1.0)
                await asyncio.sleep(max(delay, min(getattr(exc, "retry_after", None) or 0.0, 60.0)))


def _wait_honouring_retry_after(retry_state) -> float:
    exc = retry_state.outcome.exception() if retry_state.outcome else None
    backoff = wait_random_exponential(multiplier=1, max=30)(retry_state)
    retry_after = getattr(exc, "retry_after", None)
    return max(backoff, min(float(retry_after), 60.0)) if retry_after else backoff


# ---- Gemini -----------------------------------------------------------------------------------
def gemini_thinking_config(model: str) -> dict[str, Any] | None:
    """The lowest thinking setting each model family accepts (docs: thinking page, 2026-12).

    gemini-4-* and gemini-3.8-flash cannot go below "low"; other gemini-3 models accept "minimal";
    gemini-2.5 flash models take a token budget, where 0 turns thinking off."""
    m = model.lower()
    if m.startswith("gemini-4") or m.startswith("gemini-3.8"):
        return {"thinking_level": "low"}
    if m.startswith("gemini-3"):
        return {"thinking_level": "minimal"}
    if m.startswith("gemini-2.5-flash"):
        return {"thinking_budget": 0}
    return None


_RETRY_DELAY = re.compile(r"retry(?:Delay| in)\D{0,6}(\d+(?:\.\d+)?)\s*s", re.IGNORECASE)


class GeminiLLM(BaseLLM):
    """Google Gemini through the `google-genai` SDK (generateContent API, async client)."""

    provider = "gemini"

    def __init__(self, model: str | None = None, *, api_key: str | None = None, **kwargs: Any) -> None:
        super().__init__(model or DEFAULT_MODELS["gemini"], **kwargs)
        self._api_key = get_settings().gemini_api_key if api_key is None else api_key
        self._client: Any = None
        self._client_loop: Any = None

    @property
    def available(self) -> bool:
        return bool(self._api_key)

    def _aio(self) -> Any:
        from google import genai
        from google.genai import types

        loop = asyncio.get_running_loop()
        if self._client is None or self._client_loop is not loop:  # the async transport is bound to a loop
            self._client = genai.Client(
                api_key=self._api_key,
                http_options=types.HttpOptions(
                    timeout=int(get_settings().llm_timeout_s * 1000),  # milliseconds
                    retry_options=types.HttpRetryOptions(
                        attempts=1
                    ),  # retries are ours, behind the rate limiter
                ),
            )
            self._client_loop = loop
        return self._client.aio

    def _config(self, system, json_schema, temperature, max_output_tokens) -> Any:
        from google.genai import types

        kwargs: dict[str, Any] = {"max_output_tokens": max_output_tokens}
        if system:
            kwargs["system_instruction"] = system
        if json_schema is not None:
            kwargs["response_mime_type"] = "application/json"
            kwargs["response_json_schema"] = json_schema
        thinking = gemini_thinking_config(self.model)
        if thinking:
            kwargs["thinking_config"] = types.ThinkingConfig(**thinking)
        if self.model.lower().startswith("gemini-2"):  # Gemini 3.6+ and 4 ignore sampling parameters
            kwargs["temperature"] = temperature
        return types.GenerateContentConfig(**kwargs)

    @staticmethod
    def _translate(exc: Exception) -> Exception:
        from google.genai import errors

        if isinstance(exc, errors.APIError):
            code = getattr(exc, "code", None)
            message = str(getattr(exc, "message", "") or exc)[:300]
            if code == 429:
                if re.search(
                    r"per ?day|daily|quota_exceeded", f"{message} {getattr(exc, 'status', '')}", re.IGNORECASE
                ):
                    return LLMUnavailable(f"gemini: daily quota exhausted ({message})")
                found = _RETRY_DELAY.search(f"{message} {getattr(exc, 'details', '')}")
                return _Retryable(
                    f"rate limited ({message})", retry_after=float(found.group(1)) if found else None
                )
            if code in (408, 500, 502, 503, 504):
                return _Retryable(f"server error {code} ({message})")
            if code in (401, 403):
                return LLMUnavailable(f"gemini: key rejected ({code})")
            return LLMError(f"gemini: request failed ({code}): {message}")
        if isinstance(exc, TimeoutError | ConnectionError | OSError) or type(exc).__module__.split(".")[
            0
        ] in ("aiohttp", "httpx"):
            return _Retryable(f"network error ({type(exc).__name__})")
        return exc

    @staticmethod
    def _usage(meta: Any) -> tuple[int, int]:
        if meta is None:
            return 0, 0
        return (
            int(getattr(meta, "prompt_token_count", 0) or 0),
            int(getattr(meta, "candidates_token_count", 0) or 0)
            + int(getattr(meta, "thoughts_token_count", 0) or 0),
        )

    async def _complete_once(
        self, prompt, system, json_schema, temperature, max_output_tokens
    ) -> LLMResponse:
        try:
            resp = await self._aio().models.generate_content(
                model=self.model,
                contents=prompt,
                config=self._config(system, json_schema, temperature, max_output_tokens),
            )
        except TimeoutError:
            raise
        except Exception as exc:  # noqa: BLE001 - translated to our error types
            raise self._translate(exc) from exc
        text = resp.text or ""
        if not text:
            raise LLMError(f"gemini: empty response ({_finish_reason(resp)})")
        tokens_in, tokens_out = self._usage(getattr(resp, "usage_metadata", None))
        return LLMResponse(text=text, input_tokens=tokens_in, output_tokens=tokens_out, model=self.model)

    async def _stream_once(self, prompt, system, json_schema, temperature, max_output_tokens):
        parts: list[str] = []
        usage: Any = None
        try:
            stream = await self._aio().models.generate_content_stream(
                model=self.model,
                contents=prompt,
                config=self._config(system, json_schema, temperature, max_output_tokens),
            )
            async for chunk in stream:
                if getattr(chunk, "usage_metadata", None) is not None:
                    usage = chunk.usage_metadata  # keep the last one seen
                delta = chunk.text or ""
                if delta:
                    parts.append(delta)
                    yield delta
        except TimeoutError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise self._translate(exc) from exc
        if not parts:
            raise LLMError("gemini: empty response")
        tokens_in, tokens_out = self._usage(usage)
        yield LLMResponse(
            text="".join(parts), input_tokens=tokens_in, output_tokens=tokens_out, model=self.model
        )


def _finish_reason(resp: Any) -> str:
    try:
        return str(resp.candidates[0].finish_reason)
    except Exception:  # noqa: BLE001
        return "no candidates"


# ---- Anthropic (optional) ---------------------------------------------------------------------
def _closed_schema(schema: Any) -> Any:
    """Claude's structured outputs require `additionalProperties: false` on every object."""
    if isinstance(schema, dict):
        out = {k: _closed_schema(v) for k, v in schema.items()}
        if out.get("type") == "object":
            out.setdefault("additionalProperties", False)
        return out
    if isinstance(schema, list):
        return [_closed_schema(v) for v in schema]
    return schema


class AnthropicLLM(BaseLLM):
    """Claude through the `anthropic` SDK. Install the extra: `uv sync --extra anthropic`."""

    provider = "anthropic"
    _FALLBACK_BETA = "server-side-fallback-2026-07-01"

    def __init__(self, model: str | None = None, *, api_key: str | None = None, **kwargs: Any) -> None:
        super().__init__(model or DEFAULT_MODELS["anthropic"], **kwargs)
        self._api_key = get_settings().anthropic_api_key if api_key is None else api_key
        self._client: Any = None
        self._client_loop: Any = None

    @property
    def available(self) -> bool:
        if not self._api_key:
            return False
        try:
            import anthropic  # noqa: F401
        except ImportError:
            return False
        return True

    def _get_client(self) -> Any:
        import anthropic

        loop = asyncio.get_running_loop()
        if self._client is None or self._client_loop is not loop:
            self._client = anthropic.AsyncAnthropic(
                api_key=self._api_key, timeout=get_settings().llm_timeout_s, max_retries=0
            )
            self._client_loop = loop
        return self._client

    def _params(self, prompt, system, json_schema, max_output_tokens) -> dict[str, Any]:
        # No sampling parameters and no thinking config: current Claude models reject the former and
        # run adaptive thinking on their own. Effort is the latency / depth control.
        output_config: dict[str, Any] = {"effort": "low"}
        if json_schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": _closed_schema(json_schema)}
        params: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max(max_output_tokens, 4096),  # the ceiling also has to cover thinking
            "messages": [{"role": "user", "content": prompt}],
            "output_config": output_config,
            # a safety-classifier decline is re-run server-side on a fallback model instead of failing
            "betas": [self._FALLBACK_BETA],
            "fallbacks": "default",
        }
        if system:
            params["system"] = system
        return params

    @staticmethod
    def _translate(exc: Exception) -> Exception:
        import anthropic

        if isinstance(exc, anthropic.RateLimitError):
            header = (
                exc.response.headers.get("retry-after")
                if getattr(exc, "response", None) is not None
                else None
            )
            return _Retryable(
                "rate limited",
                retry_after=float(header) if header and header.replace(".", "").isdigit() else None,
            )
        if isinstance(exc, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
            return LLMUnavailable("anthropic: key rejected")
        if isinstance(exc, anthropic.APIStatusError):
            if exc.status_code >= 500 or exc.status_code in (408, 409):
                return _Retryable(f"server error {exc.status_code}")
            return LLMError(f"anthropic: request failed ({exc.status_code}): {str(exc.message)[:300]}")
        if isinstance(exc, anthropic.APIConnectionError):  # includes APITimeoutError
            return _Retryable(f"network error ({type(exc).__name__})")
        return exc

    def _finish(self, message: Any) -> LLMResponse:
        if message.stop_reason == "refusal":
            raise LLMError("anthropic: the model declined the request")
        text = "".join(block.text for block in message.content if block.type == "text")
        if not text:
            raise LLMError(f"anthropic: empty response (stop_reason={message.stop_reason})")
        return LLMResponse(
            text=text,
            input_tokens=int(message.usage.input_tokens or 0),
            output_tokens=int(message.usage.output_tokens or 0),
            model=message.model or self.model,
        )

    async def _complete_once(
        self, prompt, system, json_schema, temperature, max_output_tokens
    ) -> LLMResponse:
        try:
            message = await self._get_client().beta.messages.create(
                **self._params(prompt, system, json_schema, max_output_tokens)
            )
        except TimeoutError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise self._translate(exc) from exc
        return self._finish(message)

    async def _stream_once(self, prompt, system, json_schema, temperature, max_output_tokens):
        try:
            async with self._get_client().beta.messages.stream(
                **self._params(prompt, system, json_schema, max_output_tokens)
            ) as stream:
                async for text in stream.text_stream:
                    if text:
                        yield text
                message = await stream.get_final_message()
        except TimeoutError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise self._translate(exc) from exc
        yield self._finish(message)


# ---- fake -------------------------------------------------------------------------------------
class FakeLLM(BaseLLM):
    """Deterministic stand-in for tests and offline development; never touches the network.

    Default behaviour for the grounded-answer prompt: cite the first sentence of the first source.
    Pass `responder(prompt, system, json_schema) -> str` to script anything else, or `fail=True`
    to simulate an outage."""

    provider = "fake"

    def __init__(
        self,
        model: str | None = None,
        *,
        responder: Callable[[str, str | None, dict | None], str] | None = None,
        fail: bool = False,
        chunk_chars: int = 24,
        **kwargs: Any,
    ) -> None:
        super().__init__(model or DEFAULT_MODELS["fake"], **kwargs)
        self._responder = responder
        self._fail = fail
        self._chunk_chars = chunk_chars
        self.calls = 0

    def _text(self, prompt: str, system: str | None, json_schema: dict | None) -> str:
        self.calls += 1
        if self._fail:
            raise LLMUnavailable("fake: simulated outage")
        if self._responder is not None:
            return self._responder(prompt, system, json_schema)
        if json_schema is None:
            return "fake response " + hashlib.sha256(prompt.encode()).hexdigest()[:12]
        from .prompt import parse_sources  # local import: prompt.py does not depend on this module

        sources = parse_sources(prompt)
        if not sources:
            return json.dumps({"answerable": False, "answer": "", "citations": []})
        number, text = sources[0]
        words = text.strip().split()
        quote = " ".join(words[:25])  # a verbatim prefix of the first source (whitespace-normalised)
        return json.dumps(
            {
                "answerable": True,
                "answer": f"According to the first source: {quote} [1]",
                "citations": [{"source": number, "quote": quote}],
            }
        )

    @staticmethod
    def _count(text: str) -> int:
        return max(1, len(text) // 4)

    async def _complete_once(
        self, prompt, system, json_schema, temperature, max_output_tokens
    ) -> LLMResponse:
        text = self._text(prompt, system, json_schema)
        return LLMResponse(
            text=text, input_tokens=self._count(prompt), output_tokens=self._count(text), model=self.model
        )

    async def _stream_once(self, prompt, system, json_schema, temperature, max_output_tokens):
        text = self._text(prompt, system, json_schema)
        for i in range(0, len(text), self._chunk_chars):
            yield text[i : i + self._chunk_chars]
            await asyncio.sleep(0)
        yield LLMResponse(
            text=text, input_tokens=self._count(prompt), output_tokens=self._count(text), model=self.model
        )


# ---- factory ----------------------------------------------------------------------------------
def default_model(provider: str | None = None) -> str:
    settings = get_settings()
    provider = provider or settings.llm_provider
    return settings.llm_model or DEFAULT_MODELS[provider]


def get_llm(provider: str | None = None, model: str | None = None, cache: bool = False) -> LLM:
    """Build a provider. `model=None` -> LLM_MODEL or the provider default; `cache=True` -> on-disk cache."""
    settings = get_settings()
    provider = provider or settings.llm_provider
    model = (
        model
        or (settings.llm_model if provider == settings.llm_provider else "")
        or DEFAULT_MODELS.get(provider, "")
    )
    disk = DiskCache() if cache else None
    if provider == "gemini":
        return GeminiLLM(model, cache=disk)
    if provider == "anthropic":
        return AnthropicLLM(model, cache=disk)
    if provider == "fake":
        return FakeLLM(model, cache=disk)
    raise ValueError(f"unknown LLM provider {provider!r}")
