"""Built-in evaluation sets for post-promotion comparison."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

_REPO_ROOT = Path(__file__).resolve().parents[3]
_EVAL_DIR = _REPO_ROOT / "config" / "eval_sets"


class EvalCase(BaseModel):
    ticker: str
    start: str
    end: str


class EvalSet(BaseModel):
    id: str
    name: str
    description: str = ""
    pit_approx: bool = True
    cases: list[EvalCase] = Field(default_factory=list)


@lru_cache(maxsize=8)
def load_eval_set(eval_set_id: str = "default_v1") -> EvalSet:
    path = _EVAL_DIR / f"{eval_set_id}.json"
    if not path.is_file():
        raise FileNotFoundError(f"eval set not found: {eval_set_id} ({path})")
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return EvalSet.model_validate(data)


def list_eval_set_ids() -> list[str]:
    if not _EVAL_DIR.is_dir():
        return []
    return sorted(p.stem for p in _EVAL_DIR.glob("*.json"))
