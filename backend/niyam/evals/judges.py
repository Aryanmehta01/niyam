"""LLM-judged answer metrics: Ragas faithfulness and the answer-correctness rubric.

Both go through ``JudgeClient`` (rate limit + retry + disk cache). Ragas is driven through its
``InstructorBaseRagasLLM`` interface (ragas >= 0.4 ``ragas.metrics.collections.Faithfulness``), implemented
here by ``RagasJudgeLLM`` so that Ragas' two prompts per answer (statement extraction, then NLI verdicts)
are cached and rate-limited like every other judge call.
"""

from __future__ import annotations

import asyncio
import math
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, TypeVar

from pydantic import BaseModel

from niyam.evals.llm import JudgeClient

_MARKER = re.compile(r"\s*\[\d+(?:\s*,\s*\d+)*\]")
T = TypeVar("T", bound=BaseModel)


def strip_markers(md: str) -> str:
    return _MARKER.sub("", md).strip()


# ---------------------------------------------------------------- Ragas faithfulness


def _ragas_llm_base() -> type:
    from ragas.llms.base import InstructorBaseRagasLLM

    return InstructorBaseRagasLLM


@lru_cache(maxsize=1)
def _ragas_llm_class() -> type:
    base = _ragas_llm_base()

    class RagasJudgeLLM(base):  # type: ignore[misc, valid-type]
        def __init__(self, judge: JudgeClient):
            self.judge = judge

        async def agenerate(self, prompt: str, response_model: type[T]) -> T:
            data = await self.judge.json(prompt, schema=response_model.model_json_schema())
            return response_model.model_validate(data)

        def generate(self, prompt: str, response_model: type[T]) -> T:
            return asyncio.run(self.agenerate(prompt, response_model))

    return RagasJudgeLLM


class Faithfulness:
    def __init__(self, judge: JudgeClient):
        from ragas.metrics.collections import Faithfulness as RagasFaithfulness

        self._metric = RagasFaithfulness(llm=_ragas_llm_class()(judge))

    async def score(self, question: str, answer_markdown: str, contexts: list[str]) -> float | None:
        answer = strip_markers(answer_markdown)
        if not answer or not contexts:
            return None
        res = await self._metric.ascore(user_input=question, response=answer, retrieved_contexts=contexts)
        v = float(res.value)
        return None if math.isnan(v) else v


def ragas_available() -> bool:
    try:
        import ragas.metrics.collections  # noqa: F401
    except Exception:
        return False
    return True


# ---------------------------------------------------------------- answer correctness

RUBRIC_PATH = Path(__file__).with_name("rubrics") / "answer_correctness.md"
RUBRIC_VERSION = "answer_correctness/v1"


class KeyPoint(BaseModel):
    point: str
    status: Literal["present", "missing", "contradicted"]


class CorrectnessVerdict(BaseModel):
    key_points: list[KeyPoint]
    verdict: Literal["correct", "partially_correct", "incorrect"]
    rationale: str


VERDICT_SCORE = {"correct": 1.0, "partially_correct": 0.5, "incorrect": 0.0}


def derived_verdict(points: list[KeyPoint]) -> str:
    """Verdict implied by the key-point statuses (the rubric's own rule), used as the score so a judge
    that lists a contradiction but still says 'correct' cannot inflate the number."""
    if not points or any(p.status == "contradicted" for p in points):
        return "incorrect"
    if all(p.status == "present" for p in points):
        return "correct"
    return "partially_correct" if any(p.status == "present" for p in points) else "incorrect"


class Correctness:
    def __init__(self, judge: JudgeClient):
        self.judge = judge
        self.system = RUBRIC_PATH.read_text(encoding="utf-8")
        self.schema = CorrectnessVerdict.model_json_schema()

    async def score(
        self, question: str, reference: str, candidate_markdown: str, abstained: bool
    ) -> dict[str, Any]:
        if abstained:
            return {"score": 0.0, "verdict": "incorrect", "judge_verdict": None, "rationale": "abstained"}
        prompt = (
            f"<question>\n{question}\n</question>\n\n<reference>\n{reference}\n</reference>\n\n"
            f"<candidate>\n{strip_markers(candidate_markdown)}\n</candidate>"
        )
        data = await self.judge.json(prompt, system=self.system, schema=self.schema)
        v = CorrectnessVerdict.model_validate(data)
        verdict = derived_verdict(v.key_points)
        return {
            "score": VERDICT_SCORE[verdict],
            "verdict": verdict,
            "judge_verdict": v.verdict,
            "rationale": v.rationale,
            "key_points": [p.model_dump() for p in v.key_points],
        }
