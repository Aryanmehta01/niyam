import json

import pytest

from niyam.evals.llm import (
    BudgetExceeded,
    DiskCache,
    FakeProvider,
    JudgeClient,
    QuotaExhausted,
    RateLimiter,
    TransientError,
)


class _Clock:
    def __init__(self):
        self.t = 0.0
        self.sleeps: list[float] = []

    def now(self):
        return self.t

    async def sleep(self, s):
        self.sleeps.append(s)
        self.t += s


async def test_rate_limiter_sliding_window():
    c = _Clock()
    rl = RateLimiter(3, clock=c.now, sleep=c.sleep)
    for _ in range(3):
        await rl.acquire()
    assert c.sleeps == []
    await rl.acquire()  # 4th inside the same minute must wait ~60 s
    assert len(c.sleeps) == 1 and 59.9 < c.sleeps[0] < 60.2


def _client(tmp_path, provider, **kw):
    async def nosleep(_):
        return None

    return JudgeClient(provider, DiskCache(tmp_path), RateLimiter(1000), sleep=nosleep, **kw)


async def test_cache_makes_reruns_free(tmp_path):
    p = FakeProvider(lambda s, pr, sc: {"ok": pr})
    j = _client(tmp_path, p)
    assert await j.json("hello", schema={"type": "object"}) == {"ok": "hello"}
    assert await j.json("hello", schema={"type": "object"}) == {"ok": "hello"}
    assert p.calls == 1 and j.stats.cache_hits == 1
    # a fresh client on the same directory also hits
    j2 = _client(tmp_path, p)
    await j2.json("hello", schema={"type": "object"})
    assert p.calls == 1
    # any change in prompt/system/schema/model is a miss
    await j2.json("hello", system="sys", schema={"type": "object"})
    assert p.calls == 2
    files = list(tmp_path.rglob("*.json"))
    assert len(files) == 2 and json.loads(files[0].read_text())["model"] == "fake-judge"


class _Flaky:
    model = "flaky"

    def __init__(self, fails, exc=TransientError):
        self.fails, self.exc, self.calls = fails, exc, 0

    async def generate_json(self, system, prompt, schema, temperature):
        self.calls += 1
        if self.calls <= self.fails:
            raise self.exc("boom")
        return '{"v": 1}', {"input_tokens": 3, "output_tokens": 1}


async def test_retry_with_backoff_then_success(tmp_path):
    p = _Flaky(2)
    j = _client(tmp_path, p)
    assert await j.json("x") == {"v": 1}
    assert p.calls == 3 and j.stats.retries == 2


async def test_gives_up_after_max_attempts(tmp_path):
    j = _client(tmp_path, _Flaky(99), max_attempts=3)
    with pytest.raises(RuntimeError, match="after 3 attempts"):
        await j.json("x")


async def test_daily_quota_not_retried(tmp_path):
    p = _Flaky(99, exc=QuotaExhausted)
    j = _client(tmp_path, p)
    with pytest.raises(QuotaExhausted):
        await j.json("x")
    assert p.calls == 1


async def test_budget_counts_only_uncached_calls(tmp_path):
    p = FakeProvider(lambda s, pr, sc: {"a": 1})
    j = _client(tmp_path, p, max_calls=1)
    await j.json("one")
    await j.json("one")  # cached: free
    with pytest.raises(BudgetExceeded):
        await j.json("two")
