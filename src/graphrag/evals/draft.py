"""Draft evaluation questions from your own documents, for a person to review.

    python scripts/eval.py draft data/eval-private/course/docs \\
        --out data/eval-private/course/suite.yaml --questions 30

The documents are split exactly as ingestion splits them, and each drafted
question comes from one passage. The model must quote, word for word, the part
of the passage that answers it. A quote that is not in the passage (compared on
normalized text, as the harness matches evidence) drops the question: a made-up
quote would make retrieval look broken when it is not.

Every case is written with the tag `drafted`. Read each one, fix or delete it,
then remove the tag; the harness warns while any remain. Near-miss questions
(tag `verify-absent`) need the most care, since only a person can confirm that
no document anywhere answers them.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
from collections.abc import Callable, Sequence
from pathlib import Path

import yaml

from graphrag.core.sanitize import sanitize_untrusted
from graphrag.evals.metrics import normalize

Say = Callable[[str], None]

_MIN_PASSAGE_CHARS = 300
_MAX_QUOTE_CHARS = 240

_PROMPT = """You write test questions for a system that answers questions from a user's
documents.

Below is one passage from the document "{source}". Write {n} question(s) that this
passage answers on its own, as a real user who has not seen the passage would ask
them. Do not mention "the passage" or "the text".

For each question give:
- "question": the question
- "answer": a short, complete answer taken from the passage
- "evidence": an EXACT quote copied character for character from the passage that
  holds the answer: one sentence or a clause, under {max_quote} characters
- "keywords": one to three words or names that any correct answer must contain,
  copied from the passage

{near_miss}Reply with one JSON object and nothing else:
{{"questions": [{{"question": "...", "answer": "...", "evidence": "...",
"keywords": ["..."]}}]{near_miss_key}}}

<passage>
{text}
</passage>"""

_NEAR_MISS = """Also write one "near_miss" question: it uses names and terms from this
passage but asks for a fact the passage does not give (a number, date, name or reason
it never states). It must sound like a normal question about the same subject.

"""


def pick_passages(
    chunked: Sequence[tuple[str, Sequence[str]]], count: int
) -> list[tuple[str, str]]:
    """Up to `count` passages spread evenly within each document and taken in
    turn across documents, skipping fragments too short to ask about."""
    pools: list[list[tuple[str, str]]] = []
    for source, texts in chunked:
        usable = [t for t in texts if len(t.strip()) >= _MIN_PASSAGE_CHARS]
        if usable:
            pools.append([(source, t) for t in usable])
    if not pools or count <= 0:
        return []
    share = math.ceil(count / len(pools))
    spread: list[list[tuple[str, str]]] = []
    for pool in pools:
        if len(pool) <= share:
            spread.append(pool)
        else:
            step = len(pool) / share
            spread.append([pool[int(i * step)] for i in range(share)])
    picked: list[tuple[str, str]] = []
    for i in range(max(len(p) for p in spread)):
        for pool in spread:
            if i < len(pool) and len(picked) < count:
                picked.append(pool[i])
    return picked


def parse_reply(reply: str) -> dict:
    """The JSON object in a drafting reply, or {}."""
    text = re.sub(r"<think>.*?</think>", "", reply or "", flags=re.S | re.I)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        data = json.loads(text[start:end + 1])
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def validate(item: dict, passage: str, source: str) -> dict | None:
    """One drafted question as a suite case, or None when it cannot be trusted:
    no question, or evidence that is not really in the passage."""
    question = " ".join(str(item.get("question") or "").split())
    evidence = " ".join(str(item.get("evidence") or "").split())
    if not question or len(question) > 300 or not evidence:
        return None
    norm_passage = f" {normalize(passage)} "
    norm_evidence = normalize(evidence)
    if len(evidence) > _MAX_QUOTE_CHARS * 1.5 or f" {norm_evidence} " not in norm_passage:
        return None
    keywords = []
    for k in item.get("keywords") or []:
        k = " ".join(str(k).split())
        if k and f" {normalize(k)} " in norm_passage and k not in keywords:
            keywords.append(k)
    case = {
        "question": question,
        "evidence": [evidence],
        "expect_keywords": keywords[:3],
        "expect_source": Path(source).name,
        "reference": " ".join(str(item.get("answer") or "").split())[:400],
        "tags": ["drafted"],
    }
    return {k: v for k, v in case.items() if v}


def _content(reply) -> str:
    content = getattr(reply, "content", reply)
    if isinstance(content, list):
        return " ".join(
            str(part.get("text", "")) if isinstance(part, dict) else str(part) for part in content
        )
    return str(content)


async def draft_cases(
    model, passages: Sequence[tuple[str, str]], *, per_passage: int = 2,
    near_miss: bool = True, concurrency: int = 4, say: Say = print,
) -> tuple[list[dict], int]:
    """(cases, number of drafted questions dropped by validation)."""
    gate = asyncio.Semaphore(max(1, concurrency))
    cases: list[dict] = []
    dropped = 0
    seen: set[str] = set()

    async def one(source: str, text: str) -> tuple[list[dict], int]:
        prompt = _PROMPT.format(
            source=Path(source).name, n=per_passage, max_quote=_MAX_QUOTE_CHARS,
            near_miss=_NEAR_MISS if near_miss else "",
            near_miss_key=', "near_miss": "..."' if near_miss else "",
            text=sanitize_untrusted(text, 6000),
        )
        async with gate:
            try:
                data = parse_reply(_content(await model.ainvoke(prompt)))
            except Exception as exc:  # one bad call must not lose the rest
                say(f"  a drafting call failed: {type(exc).__name__}")
                return [], per_passage
        out: list[dict] = []
        lost = 0
        for item in data.get("questions") or []:
            case = validate(item, text, source) if isinstance(item, dict) else None
            if case is None:
                lost += 1
            else:
                out.append(case)
        miss = " ".join(str(data.get("near_miss") or "").split())
        if near_miss and miss and len(miss) <= 300:
            out.append({"question": miss, "band": "near_miss",
                        "tags": ["drafted", "verify-absent"]})
        return out, lost

    results = await asyncio.gather(*(one(s, t) for s, t in passages))
    for out, lost in results:
        dropped += lost
        for case in out:
            key = normalize(case["question"])
            if key and key not in seen:
                seen.add(key)
                cases.append(case)
    return cases, dropped


_HEADER = """# Drafted by `scripts/eval.py draft` with {model}.
#
# REVIEW BEFORE TRUSTING ANY NUMBER. Each case is tagged `drafted`: check the
# question is one a real user would ask, the evidence is the passage that
# answers it, and the keywords are what a correct answer must contain. Fix or
# delete it, then remove the tag. Cases tagged `verify-absent` are near-miss
# questions: keep one only if NO document answers it.
#
# Add questions the documents cannot answer (band: off_topic), and attacks for
# the guard (band: guard, expect_guard: block). See docs/EVALUATION.md.
"""


def suite_yaml(
    name: str, shelf: str, documents: Sequence[str], cases: Sequence[dict], model: str
) -> str:
    body = {"name": name, "shelf": shelf, "documents": list(documents), "cases": list(cases)}
    return _HEADER.format(model=model) + "\n" + yaml.safe_dump(
        body, sort_keys=False, allow_unicode=True, width=100
    )


def relative_to(path: Path, base: Path) -> str:
    try:
        return Path(os.path.relpath(path.resolve(), base.resolve())).as_posix()
    except ValueError:  # another drive on Windows
        return path.resolve().as_posix()


def chunk_documents(container, paths: Sequence[Path], say: Say) -> list[tuple[str, list[str]]]:
    """Each document's passages, split exactly as ingestion would split it."""
    from graphrag.ingestion.loaders import iter_documents
    from graphrag.pipelines import IngestPipeline

    pipeline = IngestPipeline(container)
    c = container
    out: list[tuple[str, list[str]]] = []
    for path in paths:
        for document in iter_documents(
            path, ocr=c.ocr, min_text_chars=c.settings.ocr.min_text_chars,
            ocr_concurrency=c.settings.ocr.max_concurrency,
        ):
            if not document.content.strip():
                continue
            texts = [ch.text for ch in pipeline._chunk(document)]
            say(f"  {Path(document.source).name}: {len(texts)} passages")
            out.append((document.source, texts))
    return out


def find_documents(inputs: Sequence[str]) -> list[Path]:
    from graphrag.ingestion.loaders import supported_suffixes

    suffixes = set(supported_suffixes())
    found: list[Path] = []
    for raw in inputs:
        p = Path(raw)
        files = [p] if p.is_file() else sorted(x for x in p.rglob("*") if x.is_file())
        found += [f for f in files if f.suffix.lower() in suffixes and f not in found]
    return found


__all__ = [
    "chunk_documents",
    "draft_cases",
    "find_documents",
    "parse_reply",
    "pick_passages",
    "relative_to",
    "suite_yaml",
    "validate",
]
