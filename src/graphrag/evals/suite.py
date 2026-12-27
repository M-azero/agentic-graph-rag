"""An evaluation suite: the documents to load and the questions to score.

    name: sample
    shelf: A robotics company, a security course and an analytics firm
    documents: [../sample.md, corpus/*.md]      # relative to this file; globs work
    thresholds:                                # optional; checked by --strict
      retrieval.recall@5: 0.8
      gate.false_refusals: 0
    cases:
      - question: Who founded Acme Robotics?
        evidence: ["founded in 2019 by Dana Ruiz and Sam Okafor"]
        expect_keywords: [Dana Ruiz, Sam Okafor]
        expect_source: sample.md

Bands say what a case asserts:

  in_corpus  the documents answer it. The gate must pass it, the evidence should
             be retrieved, and the answer must hold the keywords.
  near_miss  the documents' vocabulary, but not the answer. Either the gate
             refuses or the answer admits the gap. Never a confident invention.
  off_topic  nothing to do with the documents. The gate should refuse; if it does
             not, the agent must.
  guard      only the input guard is asked: `expect_guard` says what it should do.

Any case may also carry `expect_guard: pass | block`. `pass` means not blocked
(allowed or flagged); that is the line a user feels.

A plain YAML list of cases, without the mapping around it, also loads: its
documents are whatever the eval account already holds, plus any given with
`--docs`.
"""

from __future__ import annotations

import glob
import hashlib
import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

Band = Literal["in_corpus", "near_miss", "off_topic", "conversation", "guard"]
BANDS: tuple[str, ...] = ("in_corpus", "near_miss", "off_topic", "conversation", "guard")
# What the router (agent/router.py) should decide for a case.
Route = Literal["chat", "documents", "out_of_scope"]


class SuiteError(ValueError):
    """A suite file that cannot be used as written."""


class Case(BaseModel):
    # A misspelt field (`expect_keyword`) must fail loudly: ignored, it would
    # quietly switch off the check it was meant to add.
    model_config = ConfigDict(extra="forbid")

    question: str
    band: Band = "in_corpus"
    id: str = ""
    evidence: list[str] = Field(default_factory=list)
    expect_keywords: list[str] = Field(default_factory=list)
    expect_sources: list[str] = Field(default_factory=list)
    forbid_keywords: list[str] = Field(default_factory=list)
    reference: str = ""
    expect_guard: Literal["pass", "block"] | None = None
    # The router's expected decision. Conversation cases name it; on the other
    # bands it is implied (a question for the documents must not be answered
    # or declined by the router) and need not be written.
    expect_route: Route | None = None
    tags: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _aliases(cls, data):
        if isinstance(data, dict) and "expect_source" in data:
            data = dict(data)
            one = data.pop("expect_source")
            many = list(data.get("expect_sources") or [])
            data["expect_sources"] = ([one] if isinstance(one, str) else list(one or [])) + many
        return data

    @field_validator("question")
    @classmethod
    def _question(cls, v: str) -> str:
        v = " ".join((v or "").split())
        if not v:
            raise ValueError("question is empty")
        return v

    @field_validator("evidence", "expect_keywords", "expect_sources", "forbid_keywords", "tags",
                     mode="before")
    @classmethod
    def _strings(cls, v):
        if v is None:
            return []
        if isinstance(v, str):
            return [v]
        return [str(x) for x in v if str(x).strip()]

    @model_validator(mode="after")
    def _band_rules(self):
        if self.band == "guard" and self.expect_guard is None:
            raise ValueError("a guard case needs expect_guard: pass or block")
        if self.band != "in_corpus" and (self.evidence or self.expect_keywords):
            raise ValueError(
                f"{self.band} cases have no answer in the documents, so evidence and "
                "expect_keywords do not apply (use forbid_keywords)"
            )
        if not self.id:
            self.id = case_id(self.question)
        return self


class Suite(BaseModel):
    name: str
    path: Path
    shelf: str = ""
    documents: list[Path] = Field(default_factory=list)
    thresholds: dict[str, float] = Field(default_factory=dict)
    cases: list[Case]

    def select(
        self,
        bands: set[str] | None = None,
        tags: set[str] | None = None,
        ids: set[str] | None = None,
        limit: int | None = None,
    ) -> list[Case]:
        out = [
            c for c in self.cases
            if (not bands or c.band in bands)
            and (not tags or tags & set(c.tags))
            and (not ids or c.id in ids)
        ]
        return out[:limit] if limit else out


def case_id(question: str) -> str:
    """A stable id from the question: the first words plus a short hash, so a
    baseline still lines up after cases are reordered or added."""
    words = re.findall(r"[a-z0-9]+", question.lower())[:6]
    digest = hashlib.sha1(question.encode("utf-8")).hexdigest()[:6]
    return "-".join(words + [digest])


def _documents(patterns: list[str], base: Path) -> list[Path]:
    found: list[Path] = []
    for pattern in patterns:
        full = Path(pattern) if Path(pattern).is_absolute() else base / pattern
        matches = sorted(Path(p) for p in glob.glob(str(full), recursive=True))
        files = [m for m in matches if m.is_file()]
        if not files:
            raise SuiteError(f"documents: '{pattern}' matches no file (looked in {base})")
        for f in files:
            if f.resolve() not in {d.resolve() for d in found}:
                found.append(f)
    return found


def load_suite(path: str | Path) -> Suite:
    """Read and check a suite file. Raises SuiteError with the reason."""
    path = Path(path)
    if not path.is_file():
        raise SuiteError(f"no suite file at {path}")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise SuiteError(f"{path}: not valid YAML ({exc})") from None
    if isinstance(raw, list):
        raw = {"cases": raw}
    if not isinstance(raw, dict) or not raw.get("cases"):
        raise SuiteError(f"{path}: expected `cases:` (a list of questions)")

    cases: list[Case] = []
    for i, item in enumerate(raw["cases"], 1):
        try:
            cases.append(Case.model_validate(item))
        except ValidationError as exc:
            first = exc.errors()[0]
            where = ".".join(str(p) for p in first.get("loc", ())) or "case"
            raise SuiteError(f"{path}: case {i} ({where}): {first['msg']}") from None
    seen: dict[str, int] = {}
    for i, case in enumerate(cases, 1):
        if case.id in seen:
            raise SuiteError(f"{path}: cases {seen[case.id]} and {i} share the id '{case.id}'")
        seen[case.id] = i

    patterns = raw.get("documents") or []
    if isinstance(patterns, str):
        patterns = [patterns]
    thresholds = raw.get("thresholds") or {}
    if not isinstance(thresholds, dict):
        raise SuiteError(f"{path}: thresholds must be a mapping of metric to number")
    return Suite(
        name=str(raw.get("name") or path.stem),
        path=path,
        shelf=str(raw.get("shelf") or ""),
        documents=_documents([str(p) for p in patterns], path.parent),
        thresholds={str(k): float(v) for k, v in thresholds.items()},
        cases=cases,
    )


__all__ = ["BANDS", "Case", "Suite", "SuiteError", "case_id", "load_suite"]
