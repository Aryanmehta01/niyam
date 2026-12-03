"""Metadata filters, shared by every retrieval arm."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any


def _as_list(value: str | list[str] | tuple[str, ...] | None) -> list[str] | None:
    if value is None:
        return None
    items = [value] if isinstance(value, str) else list(value)
    items = [str(v).strip() for v in items if str(v).strip()]
    return items or None


def _as_date(value: date | str | None) -> date | None:
    if value is None or value == "":
        return None
    return value if isinstance(value, date) else date.fromisoformat(str(value))


@dataclass(slots=True)
class Filters:
    source_type: str | list[str] | None = None
    department: str | list[str] | None = None
    issued_from: date | None = None  # inclusive
    issued_to: date | None = None  # inclusive
    # documents.meta->>'entity' (case-insensitive). A document with no entity applies to everyone,
    # so it always passes this filter.
    entity: str | list[str] | None = None
    # Older versions (documents.meta has 'superseded_by') are left out unless this is set.
    include_superseded: bool = False

    def __post_init__(self) -> None:
        self.source_type = _as_list(self.source_type)
        self.department = _as_list(self.department)
        self.issued_from = _as_date(self.issued_from)
        self.issued_to = _as_date(self.issued_to)
        self.entity = _as_list(self.entity)
        self.include_superseded = bool(self.include_superseded)

    @classmethod
    def coerce(cls, value: Filters | Mapping[str, Any] | None) -> Filters:
        if value is None:
            return cls()
        if isinstance(value, Filters):
            return value
        known: dict[str, Any] = {
            k: value.get(k)
            for k in (
                "source_type",
                "department",
                "issued_from",
                "issued_to",
                "entity",
                "include_superseded",
            )
            if value.get(k) is not None
        }
        return cls(**known)

    @property
    def is_empty(self) -> bool:
        """True when no row is excluded (so superseded versions must be included too)."""
        return self.include_superseded and not (
            self.source_type or self.department or self.issued_from or self.issued_to or self.entity
        )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.source_type:
            out["source_type"] = self.source_type
        if self.department:
            out["department"] = self.department
        if self.issued_from:
            out["issued_from"] = self.issued_from.isoformat()
        if self.issued_to:
            out["issued_to"] = self.issued_to.isoformat()
        if self.entity:
            out["entity"] = self.entity
        if self.include_superseded:
            out["include_superseded"] = True
        return out

    def sql(self, doc_alias: str = "d") -> tuple[str, list[Any]]:
        """`AND ...` clauses over the documents table (empty string when there is no filter) + params.

        A document without an issue date never matches a date filter; a document without an entity
        always matches an entity filter.
        """
        clauses: list[str] = []
        params: list[Any] = []
        if self.source_type:
            clauses.append(f"{doc_alias}.source_type = ANY(%s)")
            params.append(self.source_type)
        if self.department:
            clauses.append(f"lower({doc_alias}.department) = ANY(%s)")
            params.append([d.lower() for d in self.department])
        if self.issued_from:
            clauses.append(f"{doc_alias}.issued_on >= %s")
            params.append(self.issued_from)
        if self.issued_to:
            clauses.append(f"{doc_alias}.issued_on <= %s")
            params.append(self.issued_to)
        if not self.include_superseded:
            clauses.append(f"coalesce({doc_alias}.meta->>'superseded_by', '') = ''")
        if self.entity:
            col = f"{doc_alias}.meta->>'entity'"
            clauses.append(f"(coalesce({col}, '') = '' OR lower({col}) = ANY(%s))")
            params.append([e.lower() for e in self.entity])
        return "".join(f" AND {c}" for c in clauses), params
