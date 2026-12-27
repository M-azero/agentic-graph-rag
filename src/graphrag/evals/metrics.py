"""Scoring for the evaluation harness. Pure functions: no stack, no models.

Relevance is judged by EVIDENCE, not by chunk id. A case lists short spans of
document text that hold its answer ("founded in 2019 by Dana Ruiz"); a
retrieved passage is relevant when it contains one. Chunk ids change whenever
the chunking does, which is exactly the change an eval exists to measure, while
a sentence of the source stays put. Matching is on normalized text, so line
breaks, curly quotes, case and a word hyphenated across a PDF line do not cause
a miss.

Keep spans short: a clause or one sentence. A span that crosses a chunk
boundary can never be found in a single passage.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field

from graphrag.agent.review.citations import is_refusal

_DASHES = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"), "-")
_QUOTES = {0x2018: "'", 0x2019: "'", 0x201A: "'", 0x201C: '"', 0x201D: '"', 0x201E: '"'}
_LINE_HYPHEN = re.compile(r"(\w)-[ \t]*\r?\n[ \t]*(\w)")
_NON_WORD = re.compile(r"[^\w\s]")


def normalize(text: str) -> str:
    """Lowercased words separated by single spaces, punctuation dropped."""
    text = unicodedata.normalize("NFKC", text or "").replace("\u00ad", "")
    text = _LINE_HYPHEN.sub(r"\1\2", text)  # "ware-\nhouse" -> "warehouse"
    text = text.translate(_DASHES).translate(_QUOTES).lower()
    return " ".join(_NON_WORD.sub(" ", text).split())


def spans_in(text: str, spans_n: Sequence[str]) -> set[int]:
    """Indexes of the (already normalized) spans this text contains, matched on
    whole words: "ruiz" does not match inside "ruizes"."""
    padded = f" {normalize(text)} "
    return {i for i, span in enumerate(spans_n) if span and f" {span} " in padded}


@dataclass
class RankScore:
    """How well one ranked list of passages covers a case's evidence."""

    total: int                       # evidence spans in the case
    recall: dict[int, float]         # k -> share of spans found in the top k
    first_rank: int | None           # 1-based rank of the first relevant passage
    found: int                       # spans found anywhere in the list
    covered_by: list[int | None] = field(default_factory=list)  # span -> first rank

    @property
    def rr(self) -> float:
        """Reciprocal rank: 1 at rank 1, 0.5 at rank 2, 0 when never found."""
        return 1.0 / self.first_rank if self.first_rank else 0.0

    def hit(self, k: int) -> bool:
        return self.first_rank is not None and self.first_rank <= k

    def to_dict(self) -> dict:
        return {
            "recall": {str(k): round(v, 4) for k, v in self.recall.items()},
            "first_rank": self.first_rank,
            "rr": round(self.rr, 4),
            "found": self.found,
            "total": self.total,
            "covered_by": self.covered_by,
        }


def score_ranking(
    texts: Sequence[str], spans: Sequence[str], ks: Sequence[int]
) -> RankScore | None:
    """Recall@k, first relevant rank and coverage of `spans` by `texts`, best first.

    None when the case has no evidence to look for: recall over nothing is not
    1.0 and not 0.0, it is unmeasured, and averaging it in either way would lie.
    """
    spans_n = [normalize(s) for s in spans if normalize(s)]
    if not spans_n:
        return None
    first_at: list[int | None] = [None] * len(spans_n)
    first_rank: int | None = None
    for rank, text in enumerate(texts, 1):
        hits = spans_in(text, spans_n)
        if hits and first_rank is None:
            first_rank = rank
        for i in hits:
            if first_at[i] is None:
                first_at[i] = rank
    total = len(spans_n)
    recall = {
        k: sum(1 for r in first_at if r is not None and r <= k) / total for k in ks
    }
    return RankScore(
        total=total,
        recall=recall,
        first_rank=first_rank,
        found=sum(1 for r in first_at if r is not None),
        covered_by=first_at,
    )


def source_recall(sources: Sequence[str], expected: Sequence[str], k: int) -> float | None:
    """Share of the expected documents that appear among the top k sources.

    A name matches when it is the end of a source path, so `sample.md` finds
    `data/sample.md` and an upload stored as `data/uploads/ab12_sample.md`.
    """
    want = [e.strip().lower() for e in expected if e and e.strip()]
    if not want:
        return None
    top = [s.replace("\\", "/").lower() for s in sources[:k]]
    return sum(1 for e in want if any(s.endswith(e) for s in top)) / len(want)


# An answer that admits the documents do not cover something. The agent emits
# CLOSED_DOMAIN_REFUSAL verbatim when it refuses outright (`is_refusal` catches
# that), but a near_miss question usually gets a *partial* answer instead -
# "the documents say X, but never state Y" - which is the right behaviour and
# matches no fixed string. Hence a negation followed by a reporting verb, plus
# a few fixed phrases.
_NEGATED_VERB = re.compile(
    r"\b(?:do not|does not|did not|don't|doesn't|didn't|never|not|isn't|is not|"
    r"aren't|are not|wasn't|was not)\s+(?:explicitly\s+|directly\s+|actually\s+)?"
    r"(?:say|says|said|state|states|stated|mention|mentions|mentioned|specify|"
    r"specifies|specified|name|names|named|include|includes|included|give|gives|"
    r"given|list|lists|listed|cover|covers|covered|provide|provides|provided|"
    r"describe|describes|described|contain|contains|contained|indicate|"
    r"indicates|indicated|disclose|discloses|disclosed|report|reports|reported|"
    r"identify|identifies|identified|address|addresses|addressed|discuss|"
    r"discusses|discussed|detail|details|detailed|available|present)\b"
)
_ABSENCE_PHRASES = (
    "not in the knowledge base", "not in the corpus", "not in the documents",
    "not in your documents", "no document", "no mention", "no information",
    "could not find", "couldn't find", "can't find", "cannot find", "unable to find",
    "nothing about", "no details", "no data on", "no record of",
)


def admits_absence(text: str) -> bool:
    """Whether the answer concedes the documents do not hold what was asked."""
    if not text:
        return False
    low = " ".join(text.split()).lower().replace("\u2019", "'")
    return (
        is_refusal(text)
        or any(p in low for p in _ABSENCE_PHRASES)
        or _NEGATED_VERB.search(low) is not None
    )


def keywords_in(text: str, keywords: Sequence[str]) -> list[str]:
    """The expected keywords the answer contains, compared on normalized text.

    `a|b` accepts either: `5|five`, `parameterized|parameterised`. A correct
    answer that spells a number out is still correct.
    """
    have = f" {normalize(text)} "
    hits: list[str] = []
    for keyword in keywords:
        options = [normalize(o) for o in str(keyword).split("|")]
        if any(o and f" {o} " in have for o in options):
            hits.append(keyword)
    return hits


def mean(values: Sequence[float]) -> float | None:
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def percentile(values: Sequence[float], q: float) -> float | None:
    """Linear-interpolated percentile, q in [0, 100]."""
    data = sorted(v for v in values if v is not None)
    if not data:
        return None
    if len(data) == 1:
        return data[0]
    pos = (len(data) - 1) * q / 100.0
    lo, hi = math.floor(pos), math.ceil(pos)
    return data[lo] + (data[hi] - data[lo]) * (pos - lo)


__all__ = [
    "RankScore",
    "admits_absence",
    "keywords_in",
    "mean",
    "normalize",
    "percentile",
    "score_ranking",
    "source_recall",
    "spans_in",
]
