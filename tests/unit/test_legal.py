"""The privacy policy's list of outside services comes from the configuration.

A hand-kept list goes stale the first time a fallback provider is added; this
one is computed from the same settings that route requests, so these tests pin
how: configured *and* credentialed providers are listed, local ones never are,
and the operator's details come from the environment, never the code.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from graphrag.config.settings import McpServerCfg, Secrets, Settings
from graphrag.legal import legal_facts


def _settings() -> Settings:
    s = Settings()
    s.llm.provider = "deepinfra"
    s.llm.fallbacks = []
    s.embeddings.provider = "sentence_transformers"
    s.retrieval.rerank.provider = "cross_encoder"
    s.retrieval.rerank.fallbacks = []
    return s


def _secrets(**values) -> Secrets:
    # model_construct, not the constructor: the constructor also reads the
    # environment and .env, and a developer's own keys must not decide a test.
    return Secrets.model_construct(**values)


def _names(facts) -> set[str]:
    return {p.name for p in facts.processors}


def test_a_configured_provider_with_its_key_is_listed():
    facts = legal_facts(_settings(), _secrets(deepinfra_api_key="x"))
    assert "DeepInfra" in _names(facts)


def test_a_provider_without_its_key_is_never_called_so_never_listed():
    facts = legal_facts(_settings(), _secrets())
    assert "DeepInfra" not in _names(facts)


def test_local_models_are_not_third_parties():
    s = _settings()
    s.llm.provider = "ollama"
    facts = legal_facts(s, _secrets())
    assert facts.processors == []


def test_web_search_and_drive_are_listed_only_when_on():
    s = _settings()
    off = legal_facts(s, _secrets())
    assert not off.web_search and not off.drive_import

    s.mcp_client.servers = [McpServerCfg(name="web", url="https://mcp.exa.ai/mcp")]
    on = legal_facts(
        s,
        _secrets(drive_client_id="c", drive_api_key="k", drive_app_id="1"),
    )
    assert on.web_search and on.drive_import
    assert {"Exa", "Google"} <= _names(on)
    exa = next(p for p in on.processors if p.name == "Exa")
    assert "never whole files" in exa.purpose


def test_operator_details_come_from_the_environment():
    facts = legal_facts(
        _settings(),
        _secrets(
            legal_operator="  Example Ltd ",
            legal_contact_email="privacy@example.com",
            legal_country="",
        ),
    )
    assert facts.operator == "Example Ltd"
    assert facts.contact_email == "privacy@example.com"
    assert facts.country is None  # blank means unset, never an empty name


def test_trace_retention_follows_the_setting():
    s = _settings()
    s.trace.ttl_seconds = 7200
    assert legal_facts(s, _secrets()).trace_minutes == 120


def test_the_legal_route_is_public():
    from graphrag.api.app import create_app
    from graphrag.container import Container

    container = Container()
    container.settings.auth.enabled = True
    # No lifespan: the route needs no database, graph or cache.
    r = TestClient(create_app(container)).get("/legal")
    assert r.status_code == 200
    body = r.json()
    assert {"operator", "contact_email", "processors", "trace_minutes"} <= set(body)
