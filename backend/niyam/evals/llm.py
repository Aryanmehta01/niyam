"""Judge LLM plumbing for the eval harness: one rate limiter, retry with backoff, an on-disk cache.

Every judge call (Ragas faithfulness and the correctness rubric) goes through ``JudgeClient.json``:

    cache hit?  -> return it (free, no rate-limit slot used)
    else        -> wait for a rate-limit slot (LLM_RPM) -> call provider -> retry transient errors
                   (429 per-minute, 5xx, timeouts) with exponential backoff + jitter -> store in cache

Daily-quota exhaustion (429 whose message names a per-day quota) is *not* retried: it raises
``QuotaExhausted`` so the runner can stop, keep everything cached so far, and resume on the next day.

Cache layout: ``data/cache/judge/<model>/<sha[:2]>/<sha>.json`` where sha = sha256 over the canonical JSON of
(model, system, prompt, schema, temperature). Changing any of those is a cache miss by construction.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import random
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

DEFAULT_JUDGE_MODEL = "gemini-3.5-flash-lite"


class LLMUnavailable(RuntimeError):
    """No key / provider disabled: the harness falls back to retrieval-only."""


class QuotaExhausted(RuntimeError):
    """Provider says the daily quota is used up. Not retried."""


class BudgetExceeded(RuntimeError):
    """This run hit its own --max-llm-calls budget."""


class RateLimiter:
    """Sliding-window limiter: at most ``rpm`` acquisitions in any 60 s window, shared by all callers."""

    def __init__(self, rpm: int, clock: Callable[[], float] = time.monotonic, sleep=asyncio.sleep):
        self.rpm = max(1, int(rpm))
        self._clock = clock
        self._sleep = sleep
        self._stamps: deque[float] = deque()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self._lock:
            while True:
                now = self._clock()
                while self._stamps and now - self._stamps[0] >= 60.0:
                    self._stamps.popleft()
                if len(self._stamps) < self.rpm:
                    self._stamps.append(now)
                    return
                await self._sleep(60.0 - (now - self._stamps[0]) + 0.05)


class DiskCache:
    def __init__(self, root: Path):
        self.root = Path(root)

    @staticmethod
    def key(model: str, payload: dict[str, Any]) -> str:
        canon = json.dumps(
            {"model": model, **payload}, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        )
        return hashlib.sha256(canon.encode("utf-8")).hexdigest()

    def _path(self, model: str, key: str) -> Path:
        safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in model)
        return self.root / safe / key[:2] / f"{key}.json"

    def get(self, model: str, key: str) -> dict[str, Any] | None:
        p = self._path(model, key)
        if not p.exists():
            return None
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def put(self, model: str, key: str, record: dict[str, Any]) -> None:
        p = self._path(model, key)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)  # atomic: a crash never leaves a half-written cache entry


class Provider(Protocol):
    model: str

    async def generate_json(
        self, system: str | None, prompt: str, schema: dict[str, Any] | None, temperature: float
    ) -> tuple[str, dict[str, int]]:
        """Return (raw JSON text, usage)."""
        ...


class TransientError(RuntimeError):
    pass


class GeminiProvider:
    """google-genai SDK (``client.aio.models.generate_content``), JSON mode with a response schema."""

    def __init__(self, api_key: str, model: str, timeout_s: float = 60.0):
        if not api_key:
            raise LLMUnavailable("GEMINI_API_KEY is not set")
        from google import genai
        from google.genai import types

        self.model = model
        self._types = types
        # SDK retries off: retries are ours, so they are counted and rate-limited.
        self._client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=int(timeout_s * 1000)),
        )

    async def generate_json(self, system, prompt, schema, temperature):
        from google.genai import errors

        types = self._types
        cfg = types.GenerateContentConfig(
            temperature=temperature,
            response_mime_type="application/json",
            system_instruction=system or None,
            response_json_schema=schema or None,
        )
        try:
            r = await self._client.aio.models.generate_content(model=self.model, contents=prompt, config=cfg)
        except errors.APIError as e:
            code = getattr(e, "code", None)
            msg = str(e)
            if code == 429:
                if "PerDay" in msg or "per day" in msg.lower() or "daily" in msg.lower():
                    raise QuotaExhausted(msg[:300]) from e
                raise TransientError(msg[:300]) from e
            if code is not None and (code >= 500 or code == 408):
                raise TransientError(msg[:300]) from e
            raise
        except TimeoutError as e:
            raise TransientError("timeout") from e
        except Exception as e:  # httpx transport errors surface under several names
            if type(e).__name__ in {"ConnectError", "ReadTimeout", "RemoteProtocolError", "ConnectTimeout"}:
                raise TransientError(type(e).__name__) from e
            raise
        u = r.usage_metadata
        usage = {
            "input_tokens": int(getattr(u, "prompt_token_count", 0) or 0),
            "output_tokens": int(getattr(u, "candidates_token_count", 0) or 0),
            "thinking_tokens": int(getattr(u, "thoughts_token_count", 0) or 0),
        }
        text = r.text or ""
        if not text.strip():
            raise TransientError("empty response")
        return text, usage


class FakeProvider:
    """Deterministic provider for tests and the offline demo: ``fn(system, prompt, schema) -> dict``."""

    def __init__(
        self, fn: Callable[[str | None, str, dict | None], dict[str, Any]], model: str = "fake-judge"
    ):
        self.model = model
        self.fn = fn
        self.calls = 0

    async def generate_json(self, system, prompt, schema, temperature):
        self.calls += 1
        return json.dumps(self.fn(system, prompt, schema)), {
            "input_tokens": len(prompt) // 4,
            "output_tokens": 10,
        }


@dataclass(slots=True)
class JudgeStats:
    calls: int = 0
    cache_hits: int = 0
    retries: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    errors: int = 0

    def as_dict(self) -> dict[str, int]:
        return {k: getattr(self, k) for k in self.__slots__}


@dataclass
class JudgeClient:
    provider: Provider
    cache: DiskCache
    limiter: RateLimiter
    max_attempts: int = 6
    base_delay_s: float = 4.0
    max_calls: int | None = None  # per-process budget of *uncached* calls
    temperature: float = 0.0
    stats: JudgeStats = field(default_factory=JudgeStats)
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep

    @property
    def model(self) -> str:
        return self.provider.model

    async def json(
        self, prompt: str, *, system: str | None = None, schema: dict[str, Any] | None = None
    ) -> dict:
        payload = {"system": system, "prompt": prompt, "schema": schema, "temperature": self.temperature}
        key = self.cache.key(self.model, payload)
        hit = self.cache.get(self.model, key)
        if hit is not None:
            self.stats.cache_hits += 1
            return hit["response"]
        if self.max_calls is not None and self.stats.calls >= self.max_calls:
            raise BudgetExceeded(f"reached --max-llm-calls={self.max_calls}")
        last: Exception | None = None
        for attempt in range(self.max_attempts):
            await self.limiter.acquire()
            self.stats.calls += 1
            try:
                text, usage = await self.provider.generate_json(system, prompt, schema, self.temperature)
                data = json.loads(text)
            except (TransientError, json.JSONDecodeError) as e:
                last = e
                self.stats.retries += 1
                delay = min(90.0, self.base_delay_s * 2**attempt) * (0.5 + random.random())
                await self.sleep(delay)
                continue
            self.stats.input_tokens += usage.get("input_tokens", 0)
            self.stats.output_tokens += usage.get("output_tokens", 0)
            self.cache.put(
                self.model,
                key,
                {
                    "model": self.model,
                    "request": payload,
                    "response": data,
                    "usage": usage,
                    "created_at": time.time(),
                },
            )
            return data
        self.stats.errors += 1
        raise RuntimeError(f"judge call failed after {self.max_attempts} attempts: {last}")


def make_judge(
    *, model: str | None = None, max_calls: int | None = None, provider: Provider | None = None
) -> JudgeClient:
    """Build the judge from settings. Raises ``LLMUnavailable`` when no key is configured."""
    from niyam.config import get_settings

    s = get_settings()
    if provider is None:
        provider = GeminiProvider(
            s.gemini_api_key, model or s.judge_model or DEFAULT_JUDGE_MODEL, s.llm_timeout_s
        )
    return JudgeClient(
        provider=provider,
        cache=DiskCache(s.cache_dir / "judge"),
        limiter=RateLimiter(s.llm_rpm),
        max_calls=max_calls,
    )


def judge_available() -> bool:
    from niyam.config import get_settings

    return bool(get_settings().gemini_api_key)
