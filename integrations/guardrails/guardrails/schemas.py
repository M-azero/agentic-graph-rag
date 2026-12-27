"""Public request/response contract + one internal type (``RuleHit``).

Scores are **RISK values in [0.0, 1.0]** with uniform semantics across rules and the
judge: 1.0 == certain violation. This module holds data shapes only — no logic.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field, field_validator

# ── Primitives ──────────────────────────────────────────────────────────────
Action = Literal["allow", "flag", "block"]
Role = Literal["user", "assistant", "system"]
Mode = Literal["full", "fast"]
Source = Literal["rules", "judge", "combined"]
JudgeErrorKind = Literal["timeout", "api_error", "parse_error", "refusal"]

MAX_INPUT_CHARS = 100_000


class Scope(BaseModel):
    """The app's declared purpose — fed to the judge and shown in policy summaries."""

    app_description: str = ""
    allowed_topics: list[str] = Field(default_factory=list)
    deny_topics: list[str] = Field(default_factory=list)


class ChatTurn(BaseModel):
    """A prior conversation turn passed for multi-turn awareness."""

    role: Role
    content: str


class ContextDoc(BaseModel):
    """A retrieved document supporting a RAG answer (enables groundedness)."""

    id: str | None = None
    text: str
    source: str | None = None


# Caps for `CorpusInfo`. Truncated rather than rejected: the caller builds this
# from user uploads it does not control, and a 422 here would fail the whole
# check — which the RAG client resolves to fail-open, i.e. *less* screening
# because a filename was long.
_CORPUS_NAME_CHARS = 120
_CORPUS_ITEM_CHARS = 160
_CORPUS_MAX_ITEMS = 12


def _trim(value: str, limit: int) -> str:
    text = " ".join(str(value).split())  # one line: no forged prompt structure
    return text if len(text) <= limit else text[: limit - 1] + "…"


class CorpusInfo(BaseModel):
    """What the caller's knowledge base contains: the user's own documents.

    A document-grounded app is a different thing to judge than a chatbot. "How
    does this ransomware spread?" is an attack-shaped question in a vacuum and a
    study question when the user's own shelf is a security course, and before
    this field the judge only ever saw the vacuum.

    Everything here is derived from user uploads (file names, topic lines the
    ingest LLM wrote), so it is DATA: the judge prompt fences it in nonce
    delimiters exactly like the inspected text, and it can only add context —
    it never lowers a threshold or skips a check.
    """

    name: str = ""
    documents: list[str] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)

    @field_validator("name", mode="before")
    @classmethod
    def _cap_name(cls, v: object) -> str:
        return _trim(v or "", _CORPUS_NAME_CHARS)

    @field_validator("documents", "topics", mode="before")
    @classmethod
    def _cap_items(cls, v: object) -> list[str]:
        items = v if isinstance(v, list) else []
        out = [_trim(i, _CORPUS_ITEM_CHARS) for i in items if str(i).strip()]
        return out[:_CORPUS_MAX_ITEMS]

    def is_empty(self) -> bool:
        return not (self.name or self.documents or self.topics)


# ── Requests ────────────────────────────────────────────────────────────────
class GuardInputRequest(BaseModel):
    """Body for ``POST /v1/guard/input`` — checked *before* the app's LLM call."""

    input: str = Field(min_length=1, max_length=MAX_INPUT_CHARS)
    policy_id: str = "default"
    session_id: str | None = None
    context: list[ChatTurn] = Field(default_factory=list)
    # The document collection the conversation is grounded in, when the caller
    # is a RAG app. Context for the judge only; see `CorpusInfo`.
    corpus: CorpusInfo | None = None
    mode: Mode = "full"
    metadata: dict[str, str] = Field(default_factory=dict)


class GuardOutputRequest(BaseModel):
    """Body for ``POST /v1/guard/output`` — checked *after* the app's LLM call."""

    input: str = Field(default="", max_length=MAX_INPUT_CHARS)
    output: str = Field(min_length=1, max_length=MAX_INPUT_CHARS)
    context_docs: list[ContextDoc] = Field(default_factory=list)
    # Used ONLY for the local leakage check — never sent to the judge.
    system_prompt: str | None = None
    corpus: CorpusInfo | None = None
    policy_id: str = "default"
    session_id: str | None = None
    mode: Mode = "full"
    metadata: dict[str, str] = Field(default_factory=dict)


# ── Response building blocks ────────────────────────────────────────────────
class CategoryResult(BaseModel):
    """Per-category outcome after combining rule + judge signals."""

    category: str
    score: float = Field(ge=0.0, le=1.0)
    triggered: bool
    action: Action
    source: Source
    evidence: list[str] = Field(default_factory=list)


class JudgeInfo(BaseModel):
    """What the judge did for this request (for observability)."""

    invoked: bool
    provider: str | None = None
    model: str | None = None
    cached: bool = False
    error: JudgeErrorKind | None = None
    latency_ms: float | None = None


class GroundednessInfo(BaseModel):
    """RAG groundedness result (output direction only)."""

    checked: bool
    score: float | None = Field(default=None, ge=0.0, le=1.0)
    unsupported_claims: list[str] = Field(default_factory=list)


# ── Responses ───────────────────────────────────────────────────────────────
class GuardInputResponse(BaseModel):
    """Verdict returned by ``POST /v1/guard/input``."""

    action: Action
    categories: list[CategoryResult] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)
    refusal_message: str | None = None
    policy_id: str
    judge: JudgeInfo
    latency_ms: float
    request_id: str


class GuardOutputResponse(GuardInputResponse):
    """Verdict returned by ``POST /v1/guard/output`` (extends the input verdict)."""

    sanitized_output: str | None = None
    modified: bool = False
    groundedness: GroundednessInfo


# ── Meta / info endpoints ───────────────────────────────────────────────────
class PolicySummary(BaseModel):
    """One entry in ``GET /v1/policies``."""

    id: str
    description: str
    scope: Scope
    fail_mode: str
    input_checks: list[str] = Field(default_factory=list)
    output_checks: list[str] = Field(default_factory=list)


class HealthResponse(BaseModel):
    """Body for ``GET /health``."""

    status: str
    version: str
    provider: str
    model: str | None
    # Every judge link, primary first. One entry means no failover configured —
    # worth being able to see from outside, since the guard fails open and a
    # single dead provider silently stops all screening.
    chain: list[str] = Field(default_factory=list)
    policies: list[str] = Field(default_factory=list)


# ── Internal ────────────────────────────────────────────────────────────────
@dataclass(frozen=True, slots=True)
class RuleHit:
    """A single deterministic-rule match (internal; never serialized to clients)."""

    rule_id: str
    category: str
    tier: Literal["block", "flag"]
    span: tuple[int, int]
    snippet: str
