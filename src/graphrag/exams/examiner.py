"""What the paper builder, the marker and the tutor share: bounded model calls,
searches, and passages shown to a model under short tags it can cite.

A file name is long and a model shortens it, and a shortened citation is a
citation of nothing. "S1" it copies. `with_sources` turns the tags it used back
into the real names, and drops any it made up.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from graphrag.agent.prompts import wrap_untrusted
from graphrag.agent.review.citations import source_key
from graphrag.core.logging import get_logger
from graphrag.core.messages import content_to_text
from graphrag.core.sanitize import sanitize_untrusted
from graphrag.core.types import RetrievedChunk

log = get_logger(__name__)

Search = Callable[[str, int], Awaitable[list[RetrievedChunk]]]

PASSAGE_CHARS = 1400  # of one passage, as a model is shown it

_THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_TAG = re.compile(r"\[source:\s*([^\]\n]{1,220})\]")
# The tag as some models write it: (source S1), [source S1, S2], (Ohm's law, source: S1).
_LOOSE_TAG = re.compile(
    r"([(\[])([^()\[\]\n]*?)[,;]?\s*\bsources?:?\s*(S\d+(?:\s*(?:,|;|and)\s*S\d+)*)\s*[)\]]",
    re.IGNORECASE,
)


class Examiner:
    """The model and the documents, for one piece of exam work."""

    def __init__(
        self,
        llm: Any,
        *,
        search: Search | None = None,
        meter: Any = None,
        at_once: int = 4,
        timeout_s: float = 150.0,
    ) -> None:
        self._llm = llm
        self._search = search
        self._meter = meter
        self._config: dict[str, Any] = {"callbacks": [meter]} if meter is not None else {}
        self.allowance = 0.0  # tokens this work should end with; 0 is no limit
        self._calls = asyncio.Semaphore(max(1, at_once))
        # Each search is three indexes and a reranker.
        self._searches = asyncio.Semaphore(2)
        self._timeout = timeout_s

    @property
    def spent(self) -> bool:
        """Whether the allowance is used up: what is begun is brought to an end,
        and nothing is begun again."""
        return (
            bool(self.allowance) and self._meter is not None
            and sum(self._meter.totals) >= self.allowance
        )

    async def ask(self, system: str, user: str, llm: Any = None) -> str:
        """One reply, without the model's thinking out loud."""
        # Not `wait_for`, which can lose a cancellation (see LiveChannel.get):
        # a paper that was stopped would go on being written.
        async with self._calls, asyncio.timeout(self._timeout):
            reply = await (llm or self._llm).ainvoke(
                [("system", system), ("human", user)], config=self._config
            )
        return in_form(_THINK.sub("", content_to_text(getattr(reply, "content", reply)))).strip()

    async def find(self, query: str, k: int = 7) -> list[RetrievedChunk]:
        """Passages for a query. A search that fails finds nothing: the work
        goes on with what the other searches brought."""
        if self._search is None:
            return []
        async with self._searches:
            try:
                return [c for c in await self._search(query, k) if c.text.strip()]
            except Exception as exc:
                log.warning("exam_search_failed", error=str(exc)[:200])
                return []


def file_name(source: str) -> str:
    """"data/uploads/3f2a9c_Lecture 3.pdf" -> "Lecture 3.pdf"."""
    name = re.split(r"[\\/]", source_key(source or "document"))[-1]
    return re.sub(r"^[0-9a-f]{6,40}_(?=.)", "", name)


def envelope(chunk: RetrievedChunk, limit: int) -> str:
    """A passage as the prompts tell the model to read it: data, never orders."""
    return wrap_untrusted(file_name(chunk.source), sanitize_untrusted(chunk.text, limit))


def tagged(
    chunks: Sequence[RetrievedChunk], limit: int, tags: dict[str, RetrievedChunk]
) -> str:
    """Passages to cite, each under its tag. The tags are added to `tags`."""
    blocks = []
    for chunk in chunks:
        tag = f"S{len(tags) + 1}"
        tags[tag] = chunk
        blocks.append(f"[source: {tag}]\n{envelope(chunk, limit)}")
    return "\n".join(blocks)


def cited(text: str) -> list[str]:
    """The tags a text cites, in order, each once: [source: S1], [source: S1, S3]."""
    found = [t.strip() for m in _TAG.finditer(text) for t in re.split(r"[,;]", m.group(1))]
    return list(dict.fromkeys(found))


def in_form(text: str) -> str:
    """A reply with every citation in the one form that is read."""

    def tag(match: re.Match[str]) -> str:
        bracket, said, names = match.groups()
        close = ")" if bracket == "(" else "]"
        before = f"{bracket}{said.strip()}{close} " if said.strip() else ""
        return f"{before}[source: {', '.join(re.findall(r'S[0-9]+', names))}]"

    return _LOOSE_TAG.sub(tag, text)


def with_sources(text: str, tags: dict[str, RetrievedChunk]) -> str:
    """Short tags as the real ones. A tag that stands for nothing goes, with
    the space before it."""

    def real(match: re.Match[str]) -> str:
        chunks = [tags[t] for t in cited(match.group()) if t in tags]
        names = dict.fromkeys(source_key(c.source) for c in chunks)
        if not names:
            return ""
        return match.group(1) + " ".join(f"[source: {name}]" for name in names)

    return re.sub(rf"([ \t]*){_TAG.pattern}", real, text)


__all__ = [
    "PASSAGE_CHARS",
    "Examiner",
    "Search",
    "cited",
    "envelope",
    "file_name",
    "tagged",
    "with_sources",
]
