"""Run files on disk and the headline pointer. Dependency-free so the API can import it cheaply.

    evals/runs/<YYYYmmddTHHMMSSZ>_<label>.json   one ablation run (SPEC §7 shape)
    evals/runs/<same stem>.md                     its Markdown before/after table
    evals/runs/latest.json                        {"run_id", "file", "marked_at"}: the headline run
    evals/runs/calibration.json                   abstention threshold for the API (see calibrate.py)

API usage::

    from niyam.evals.store import list_runs, load_run, latest_run
    list_runs()      -> [{id, created_at, label, n_questions, configs, fake, headline}]   (newest first)
    load_run(id)     -> dict | None
    latest_run()     -> dict | None   (the headline run; None until one is marked)
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

RESERVED = {"latest.json", "calibration.json"}
_SAFE_ID = re.compile(r"^[A-Za-z0-9_\-.]+$")


def runs_dir(root: Path | None = None) -> Path:
    if root is not None:
        return Path(root)
    from niyam.config import get_settings

    return get_settings().evals_dir / "runs"


def _run_files(root: Path) -> list[Path]:
    if not root.exists():
        return []
    return sorted(
        (
            p
            for p in root.glob("*.json")
            if p.name not in RESERVED and not p.name.endswith(".calibration.json")
        ),
        reverse=True,
    )


def load_run(run_id: str, root: Path | None = None) -> dict[str, Any] | None:
    if not _SAFE_ID.match(run_id or ""):
        return None  # no path traversal through the API
    p = runs_dir(root) / f"{run_id}.json"
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def headline_id(root: Path | None = None) -> str | None:
    p = runs_dir(root) / "latest.json"
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8")).get("run_id")


def list_runs(root: Path | None = None) -> list[dict[str, Any]]:
    root = runs_dir(root)
    head = headline_id(root)
    out = []
    for p in _run_files(root):
        try:
            r = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        out.append(
            {
                "id": r.get("id", p.stem),
                "created_at": r.get("created_at"),
                "label": r.get("label"),
                "n_questions": (r.get("golden") or {}).get("n"),
                "configs": list((r.get("configs") or {}).keys()),
                "fake": bool(r.get("fake")),
                "headline": r.get("id", p.stem) == head,
            }
        )
    return out


def latest_run(root: Path | None = None) -> dict[str, Any] | None:
    rid = headline_id(root)
    return load_run(rid, root) if rid else None


def mark_headline(run_id: str, root: Path | None = None) -> Path:
    root = runs_dir(root)
    run = load_run(run_id, root)
    if run is None:
        raise FileNotFoundError(f"no run {run_id!r} in {root}")
    if run.get("fake"):
        raise ValueError("refusing to mark a fake (sample-data) run as the headline")
    if run.get("status") != "complete":
        raise ValueError(f"run {run_id} is {run.get('status')!r}; finish it (rerun resumes from cache) first")
    p = root / "latest.json"
    p.write_text(
        json.dumps(
            {
                "run_id": run_id,
                "file": f"{run_id}.json",
                "marked_at": datetime.now(UTC).isoformat(timespec="seconds"),
            },
            indent=2,
        )
        + "\n"
    )
    return p


def save_run(run: dict[str, Any], root: Path | None = None) -> Path:
    root = runs_dir(root)
    root.mkdir(parents=True, exist_ok=True)
    p = root / f"{run['id']}.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(run, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    tmp.replace(p)
    return p
