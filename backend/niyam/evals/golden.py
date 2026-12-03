"""Golden-set schema (SPEC §7) and loader."""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from niyam.evals.text import normalize_ws

QuestionType = Literal["factual", "numeric", "procedural", "definition", "multi_passage", "unanswerable"]
QUESTION_TYPES: tuple[str, ...] = (
    "factual",
    "numeric",
    "procedural",
    "definition",
    "multi_passage",
    "unanswerable",
)
_ID = re.compile(r"^[a-z0-9][a-z0-9_\-]{1,63}$")


class GoldPassage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    document_id: str = Field(min_length=1)
    passage: str = Field(min_length=20, description="verbatim text from the document (whitespace may differ)")

    @field_validator("passage")
    @classmethod
    def _norm(cls, v: str) -> str:
        v = normalize_ws(v)
        if len(v.split()) < 5:
            raise ValueError("passage must be at least 5 words; anchor on a full clause, not a phrase")
        return v


class GoldenQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    question: str = Field(min_length=10)
    type: QuestionType
    gold: list[GoldPassage] = Field(default_factory=list)
    reference_answer: str = ""
    notes: str = ""

    @field_validator("id")
    @classmethod
    def _id(cls, v: str) -> str:
        if not _ID.match(v):
            raise ValueError("id must be lower-case [a-z0-9_-], 2-64 chars, e.g. 'q001'")
        return v

    @field_validator("question", "reference_answer", "notes")
    @classmethod
    def _strip(cls, v: str) -> str:
        return normalize_ws(v)

    @model_validator(mode="after")
    def _consistency(self) -> GoldenQuestion:
        if self.type == "unanswerable":
            if self.gold:
                raise ValueError("unanswerable questions must have an empty gold list")
        else:
            if not self.gold:
                raise ValueError(f"{self.type} question needs at least one gold passage")
            if not self.reference_answer:
                raise ValueError("answerable questions need a reference_answer")
        if self.type == "multi_passage" and len(self.gold) < 2:
            raise ValueError("multi_passage questions need at least two gold passages")
        if len({(g.document_id, g.passage) for g in self.gold}) != len(self.gold):
            raise ValueError("duplicate gold passage")
        return self

    @property
    def answerable(self) -> bool:
        return self.type != "unanswerable"


class GoldenSet(BaseModel):
    version: str
    path: str
    questions: list[GoldenQuestion]

    @property
    def n(self) -> int:
        return len(self.questions)

    def by_type(self) -> dict[str, int]:
        c: Counter[str] = Counter(q.type for q in self.questions)
        return {t: c.get(t, 0) for t in QUESTION_TYPES}


class GoldenLoadError(Exception):
    def __init__(self, errors: list[str]):
        super().__init__("\n".join(errors))
        self.errors = errors


def version_from_path(path: Path) -> str:
    m = re.search(r"golden_(v[\w.\-]+)\.jsonl$", path.name)
    return m.group(1) if m else path.stem


def load_golden(path: Path | str, *, strict_ids: bool = True) -> GoldenSet:
    """Parse and validate a golden JSONL file. Collects every line's errors before raising."""
    path = Path(path)
    errors: list[str] = []
    qs: list[GoldenQuestion] = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("//"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as e:
            errors.append(f"line {lineno}: invalid JSON: {e.msg}")
            continue
        try:
            qs.append(GoldenQuestion.model_validate(obj))
        except ValidationError as e:
            qid = obj.get("id", "?") if isinstance(obj, dict) else "?"
            for err in e.errors():
                loc = ".".join(str(x) for x in err["loc"]) or "<root>"
                errors.append(f"line {lineno} ({qid}): {loc}: {err['msg']}")
    if strict_ids:
        dup = [i for i, c in Counter(q.id for q in qs).items() if c > 1]
        errors.extend(f"duplicate id: {i}" for i in sorted(dup))
    if errors:
        raise GoldenLoadError(errors)
    return GoldenSet(version=version_from_path(path), path=str(path), questions=qs)
