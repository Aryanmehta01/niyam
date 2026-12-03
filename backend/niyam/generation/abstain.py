"""When to answer "not found": the score gate and where its threshold comes from."""

from __future__ import annotations

import json
import math

import structlog

from niyam.config import get_settings

log = structlog.get_logger(__name__)

NOT_FOUND_TEXT = "Not found in the indexed RBI documents."

# Used only until the evals owner ships a calibrated value. It is a raw cross-encoder logit for
# Xenova/ms-marco-MiniLM-L-6-v2 and it is NOT calibrated: it is set low on purpose, so that the gate
# only fires when even the best passage is clearly unrelated and the model decides the rest.
FALLBACK_THRESHOLD = -3.0

CALIBRATION_FILE = "calibration.json"  # under settings.evals_dir / "runs"

# abstain_reason values
NO_RESULTS = "no_results"
LOW_CONFIDENCE = "low_retrieval_confidence"
NOT_ANSWERABLE = "not_answerable"
NO_VERIFIED_CITATIONS = "no_verified_citations"
LLM_UNAVAILABLE = "llm_unavailable"
MODEL_OUTPUT_INVALID = "model_output_invalid"


def resolve_threshold() -> tuple[float, str]:
    """(threshold, source) with source in {"env", "calibrated", "fallback"}. See retrieval/README.md."""
    settings = get_settings()
    if settings.abstain_threshold is not None:
        return float(settings.abstain_threshold), "env"
    path = settings.evals_dir / "runs" / CALIBRATION_FILE
    try:
        data = json.loads(path.read_text())
        value = float(data["abstain_threshold"])
        if not math.isfinite(value):
            raise ValueError("abstain_threshold is not finite")
        model = data.get("reranker_model")
        if model and model != settings.reranker_model:
            log.warning(
                "calibration_ignored",
                reason="reranker_model mismatch",
                calibrated_for=model,
                configured=settings.reranker_model,
            )
        else:
            return value, "calibrated"
    except FileNotFoundError:
        pass
    except (OSError, ValueError, KeyError, TypeError) as exc:
        log.warning("calibration_unreadable", path=str(path), error=str(exc))
    return FALLBACK_THRESHOLD, "fallback"


def below_threshold(top_rerank_score: float | None, threshold: float) -> bool:
    """The gate applies only when a reranker produced a score."""
    return top_rerank_score is not None and top_rerank_score < threshold
