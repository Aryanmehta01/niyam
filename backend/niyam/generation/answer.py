"""Question -> retrieval -> grounded generation -> verified, cited answer (or an honest abstention)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from typing import Any

import structlog

from niyam.retrieval.pipeline import Filters, RetrievalResult, StageEvent, iter_retrieve
from niyam.types import Hit

from . import abstain
from .llm import LLM, LLMError, LLMResponse, LLMUnavailable, default_model, get_llm
from .prompt import (
    ANSWER_SCHEMA,
    SYSTEM_PROMPT,
    AnswerStreamReader,
    build_prompt,
    citations_from_model,
    parse_model_json,
)
from .verify import Citation, verify_answer

log = structlog.get_logger(__name__)

__all__ = ["Answer", "Citation", "answer", "answer_events"]

MAX_OUTPUT_TOKENS = 2048
_TIMING_KEYS = ("bm25", "dense", "fuse", "rerank", "generate", "total")


@dataclass(slots=True)
class Answer:
    question: str
    config: str
    abstained: bool
    abstain_reason: str | None
    answer_markdown: str
    citations: list[Citation]
    context_chunk_ids: list[int]
    timings_ms: dict[str, float]
    model: str
    usage: dict[str, int]
    # not part of the HTTP shape; for evals
    context: list[Hit] = field(default_factory=list)
    retrieval: RetrievalResult | None = None
    top_score: float | None = None
    raw_answer: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """The HTTP `Answer` shape of SPEC §6."""
        return {
            "question": self.question,
            "config": self.config,
            "abstained": self.abstained,
            "abstain_reason": self.abstain_reason,
            "answer_markdown": self.answer_markdown,
            "citations": [c.to_dict() for c in self.citations],
            "context_chunk_ids": list(self.context_chunk_ids),
            "timings_ms": dict(self.timings_ms),
            "model": self.model,
            "usage": dict(self.usage),
        }


async def answer_events(
    question: str,
    config: str | None = None,
    *,
    filters: Filters | Mapping[str, Any] | None = None,
    top_k: int | None = None,
    include_superseded: bool | None = None,
    llm: LLM | None = None,
    abstain_threshold: float | None = None,
    stream: bool = True,
    llm_deadline_s: float | None = None,
) -> AsyncIterator[tuple[str, Any]]:
    """The whole flow as events, in the order of the `/api/ask` SSE contract:

    ("stage", StageEvent)* -> ("context", list[Hit]) -> ("token", str)* -> ("final", Answer)

    `stream=False` uses one non-streaming (cacheable) LLM call and emits no tokens. `llm_deadline_s`
    bounds the whole generation step including rate-limit waits and retries (None = no overall bound).
    Invalid input and retrieval failures raise; LLM failures become an abstention.
    """
    started = time.perf_counter()
    retrieval: RetrievalResult | None = None
    async for item in iter_retrieve(question, config, top_k, filters, include_superseded=include_superseded):
        if isinstance(item, StageEvent):
            yield "stage", item
        else:
            retrieval = item
    assert retrieval is not None
    context = retrieval.results
    yield "context", context

    llm = llm or get_llm()
    usage = {"input_tokens": 0, "output_tokens": 0}
    generate_ms = 0.0
    raw_answer: str | None = None
    markdown = abstain.NOT_FOUND_TEXT
    citations: list[Citation] = []
    reason: str | None = None
    model_name = getattr(llm, "model", "") or default_model()

    threshold = abstain.resolve_threshold()[0] if abstain_threshold is None else abstain_threshold
    if not context:
        reason = abstain.NO_RESULTS
    elif abstain.below_threshold(retrieval.top_rerank_score, threshold):
        reason = abstain.LOW_CONFIDENCE
    else:
        prompt = build_prompt(retrieval.question, context)
        t = time.perf_counter()
        response: LLMResponse | None = None
        try:
            async with asyncio.timeout(llm_deadline_s):
                if stream:
                    reader = AnswerStreamReader()
                    async for piece in llm.stream(
                        prompt,
                        system=SYSTEM_PROMPT,
                        json_schema=ANSWER_SCHEMA,
                        max_output_tokens=MAX_OUTPUT_TOKENS,
                    ):
                        if isinstance(piece, LLMResponse):
                            response = piece
                        else:
                            text = reader.feed(piece)
                            if text:
                                yield "token", text
                else:
                    response = await llm.complete(
                        prompt,
                        system=SYSTEM_PROMPT,
                        json_schema=ANSWER_SCHEMA,
                        max_output_tokens=MAX_OUTPUT_TOKENS,
                    )
        except (LLMUnavailable, TimeoutError) as exc:
            log.warning("llm_unavailable", error=str(exc) or type(exc).__name__, model=model_name)
            reason = abstain.LLM_UNAVAILABLE
        except LLMError as exc:
            log.warning("llm_error", error=str(exc), model=model_name)
            reason = abstain.MODEL_OUTPUT_INVALID
        generate_ms = round((time.perf_counter() - t) * 1000.0, 2)

        if response is not None and reason is None:
            usage = {"input_tokens": response.input_tokens, "output_tokens": response.output_tokens}
            model_name = response.model or model_name
            try:
                data = parse_model_json(response.text)
            except ValueError:
                log.warning("model_output_invalid", model=model_name, head=response.text[:120])
                reason = abstain.MODEL_OUTPUT_INVALID
            else:
                raw_answer = str(data.get("answer") or "")
                cited = data.get("citations")
                raw_citations: list[Any] = citations_from_model(cited, context)
                if data.get("answerable") is not True or not raw_answer.strip():
                    reason = abstain.NOT_ANSWERABLE
                else:
                    verified = verify_answer(raw_answer, raw_citations, context)
                    if verified.citations and verified.markdown:
                        markdown, citations = verified.markdown, verified.citations
                    else:
                        reason = abstain.NO_VERIFIED_CITATIONS
                    if verified.dropped_citations or verified.dropped_sentences:
                        log.info(
                            "citations_dropped",
                            citations=verified.dropped_citations,
                            sentences=verified.dropped_sentences,
                            kept=len(verified.citations),
                        )
        elif response is None and reason is None:
            reason = abstain.LLM_UNAVAILABLE

    timings = {key: float(retrieval.timings_ms.get(key, 0.0)) for key in _TIMING_KEYS}
    timings["generate"] = generate_ms
    timings["total"] = round((time.perf_counter() - started) * 1000.0, 2)
    yield (
        "final",
        Answer(
            question=retrieval.question,
            config=retrieval.config,
            abstained=reason is not None,
            abstain_reason=reason,
            answer_markdown=markdown,
            citations=citations,
            context_chunk_ids=[h.chunk_id for h in context],
            timings_ms=timings,
            model=model_name,
            usage=usage,
            context=context,
            retrieval=retrieval,
            top_score=retrieval.top_rerank_score,
            raw_answer=raw_answer,
        ),
    )


async def answer(
    question: str,
    config: str | None = None,
    *,
    filters: Filters | Mapping[str, Any] | None = None,
    top_k: int | None = None,
    include_superseded: bool | None = None,
    llm: LLM | None = None,
    abstain_threshold: float | None = None,
) -> Answer:
    """Answer a question (non-streaming). See retrieval/README.md for the contract."""
    result: Answer | None = None
    async for kind, payload in answer_events(
        question,
        config,
        filters=filters,
        top_k=top_k,
        include_superseded=include_superseded,
        llm=llm,
        abstain_threshold=abstain_threshold,
        stream=False,
    ):
        if kind == "final":
            result = payload
    assert result is not None
    return result
