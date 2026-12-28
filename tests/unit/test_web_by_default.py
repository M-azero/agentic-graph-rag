"""Web search on by default, without turning a shelf into an open chatbot.

With outside tools on, the relevance gate used to be skipped outright, so an
unrelated request ("write me a poem") was overruled by "evidence" that never
existed and answered from the web. Now the gate still probes, and:
  - a question on the shelf's subject that the files don't cover goes on, and
    the agent may search the web for it;
  - a request the router calls unrelated is still declined unless the
    documents really match it;
  - the router is told the shelf can search, so "documents" means the subject.
"""

from __future__ import annotations

import asyncio

from test_router_flow import HISTORY, _CountingService, _route, _run_screen

from graphrag.agent.router import WEB_NOTE, build_messages
from graphrag.api.routers.query import GuardContext
from graphrag.config.settings import RetrievalCfg, RouterCfg, Secrets, Settings
from graphrag.container import Container
from graphrag.usage import TokenMeter


def _screen(router, question: str, top_score: float, *, external: bool, history=None):
    service = _CountingService(top_score=top_score)
    settings = Settings(retrieval=RetrievalCfg(min_relevance=0.5), router=RouterCfg(enabled=True))
    container = Container(settings, Secrets(GRAPHRAG_REDIS_URL="redis://127.0.0.1:1/0"))
    container.__dict__["router_llm"] = router
    _, decision, passed, _ = _run_screen(
        container.guardrails, question, GuardContext(history=history or []), service,
        container, "tenant", TokenMeter(), None, external,
    )
    return service, decision, passed


def test_an_on_topic_gap_goes_to_the_agent_when_web_search_is_on():
    _, decision, passed = _screen(
        _route("documents", standalone="What is the newest ROS release?"),
        "What is the newest ROS release?", top_score=0.1, external=True,
    )
    assert decision.route == "documents" and passed


def test_the_same_gap_is_refused_on_a_documents_only_shelf():
    _, decision, passed = _screen(
        _route("documents", standalone="What is the newest ROS release?"),
        "What is the newest ROS release?", top_score=0.1, external=False,
    )
    assert decision.route == "documents" and not passed


def test_an_unrelated_request_is_still_declined_with_web_search_on():
    service, decision, passed = _screen(
        _route("out_of_scope", standalone="Write me a haiku.", reply="I can only help with..."),
        "Write me a haiku.", top_score=0.1, external=True,
    )
    assert decision.route == "out_of_scope" and decision.answered_here
    assert not passed
    assert service.probed  # the documents were checked before declining


def test_the_documents_still_overrule_the_router_with_web_search_on():
    _, decision, passed = _screen(
        _route("out_of_scope", standalone="When is Lab 4 due?", reply="No."),
        "When is Lab 4 due?", top_score=0.9, external=True,
    )
    assert decision.route == "documents" and decision.decided_by == "evidence" and passed


def test_a_follow_up_gap_goes_on_too():
    _, decision, passed = _screen(
        _route("documents", standalone="And what changed in the latest version?"),
        "and the latest version?", top_score=0.1, external=True, history=HISTORY,
    )
    assert passed


def test_the_router_is_told_the_shelf_can_search():
    with_web = build_messages("q", [], {"name": "Robotics"}, web=True)[1][1]
    without = build_messages("q", [], {"name": "Robotics"})[1][1]
    assert WEB_NOTE in with_web and WEB_NOTE not in without
    # Ours, outside the fences around the profile and the message.
    assert with_web.index(WEB_NOTE) > with_web.index("</documents>")
    assert with_web.index(WEB_NOTE) < with_web.index("<<<")


def test_the_web_flag_reaches_the_router():
    router = _route("documents", standalone="q")
    _screen(router, "q", top_score=0.9, external=True)
    assert WEB_NOTE in router.prompts[0][1][1]


def test_shelves_default_to_web_search_on():
    from graphrag.api.schemas import ShelfInfo
    from graphrag.db.models import Shelf

    assert ShelfInfo(name="x").external_tools is True
    column = Shelf.__table__.c.external_tools
    assert column.default.arg is True
    assert str(column.server_default.arg) == "true"


def test_no_row_means_on():
    """The implicit default shelf has no row until its owner changes it."""
    from graphrag import shelves as shelves_mod
    from graphrag.shelves import ShelfRef

    class _Result:
        def scalar_one_or_none(self):
            return None

    class _Session:
        async def execute(self, query):
            return _Result()

    class _Scope:
        async def __aenter__(self):
            return _Session()

        async def __aexit__(self, *exc):
            return False

    original = shelves_mod.session_scope
    shelves_mod.session_scope = lambda db: _Scope()
    try:
        user = type("U", (), {"user_id": "00000000-0000-0000-0000-000000000001",
                              "tenant_id": "t"})()
        on = asyncio.run(
            shelves_mod.shelf_uses_external_tools(object(), user, ShelfRef.default())
        )
    finally:
        shelves_mod.session_scope = original
    assert on is True
