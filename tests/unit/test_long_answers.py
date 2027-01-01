"""An answer longer than the reviser or the repair can read in one call stays
whole. Shown its first part, they rewrote that and returned it as the answer:
a quiz of twenty questions came back with seven."""

from __future__ import annotations

from graphrag.agent.review.citations import verify_citations
from graphrag.agent.review.repair import repair_ungrounded
from graphrag.agent.review.revise import revise
from graphrag.agent.review.state import FLAGGED, OK

LINE = "A claim that is supported by the notes. [source: a.pdf]\n"
LONG = LINE * 400


class _Never:
    async def ainvoke(self, prompt, config=None):
        raise AssertionError("a long answer must not be rewritten")

    async def astream(self, prompt, config=None):
        raise AssertionError("a long answer must not be rewritten")
        yield


async def test_a_long_draft_is_not_rewritten():
    report = verify_citations(LONG, {"a.pdf"})
    assert await revise(_Never(), LONG, {"a.pdf"}, report) == (LONG, OK)


async def test_invented_citations_still_come_out_of_a_long_draft():
    draft = LONG + "An invention. [source: ghost.pdf]"
    answer, outcome = await revise(
        _Never(), draft, {"a.pdf"}, verify_citations(draft, {"a.pdf"}))
    assert outcome == FLAGGED and "ghost.pdf" not in answer
    assert answer.count("[source: a.pdf]") == 400


async def test_a_long_answer_is_kept_and_marked_rather_than_repaired():
    """None means: keep the original, marked for the reader to check."""
    assert await repair_ungrounded(_Never(), "q", LONG, [("a.pdf", "x")], ["a claim"]) is None
