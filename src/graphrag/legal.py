"""The facts the privacy policy and terms pages state, read from the running
configuration rather than written by hand.

A hand-written list of "who receives your data" goes stale the first time a
provider is added to a fallback chain. This one is computed from the same
settings that route the requests: every `provider` field anywhere in the
configuration, outside tools (web search) and Google Drive import. A local
model (Ollama, sentence-transformers, Tesseract) is not a third party and is
left out.

Who runs the site comes from the environment (`GRAPHRAG_LEGAL_*`), never from
the code: the repository is public and must not name the operator.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel

# provider id -> (company, where it is based)
_COMPANIES: dict[str, tuple[str, str]] = {
    "anthropic": ("Anthropic", "United States"),
    "cohere": ("Cohere", "Canada"),
    "deepinfra": ("DeepInfra", "United States"),
    "deepseek": ("DeepSeek", "China"),
    "fireworks": ("Fireworks AI", "United States"),
    "gemini": ("Google", "United States"),
    "google": ("Google", "United States"),
    "groq": ("Groq", "United States"),
    "jina": ("Jina AI", "Germany"),
    "mistral": ("Mistral AI", "France"),
    "openai": ("OpenAI", "United States"),
    "openrouter": ("OpenRouter", "United States"),
    "qwen": ("Alibaba Cloud", "China"),
    "together": ("Together AI", "United States"),
    "voyage": ("Voyage AI", "United States"),
    # Email delivery
    "brevo": ("Brevo", "France"),
    "resend": ("Resend", "United States"),
}

# Runs on this server, or is not a service at all.
_LOCAL = {
    "", "console", "cross_encoder", "duckdb", "fake", "local", "neo4j", "none", "noop",
    "ollama", "sentence_transformers", "tesseract",
}

_KNOWN_HOSTS = {"exa.ai": ("Exa", "United States")}

# Services that are not chat models, and the secret each one needs. A provider
# named in the configuration but without its key is never called, so it is
# not listed: the page names who really receives data, not who could.
_OTHER_KEYS = {
    "brevo": "brevo_api_key",
    "cohere": "cohere_api_key",
    "deepinfra": "deepinfra_api_key",
    "resend": "resend_api_key",
    "voyage": "voyage_api_key",
}


def _usable(provider: str, secrets) -> bool:
    from graphrag.llm.factory import _CREDENTIAL

    field = _CREDENTIAL.get(provider) or _OTHER_KEYS.get(provider)
    if field is None:  # no key known for it: list it rather than hide it
        return True
    return bool(getattr(secrets, field, None))

AI_PURPOSE = (
    "Runs the AI models: reads your question and the matching passages from your "
    "documents to write the answer, and turns new documents into searchable text."
)
EMAIL_PURPOSE = "Sends account emails (sign-up codes, password resets): your email address."
SEARCH_PURPOSE = (
    "Web search, when the assistant decides it needs it: the search words it writes, "
    "based on your question (they can include words from your documents, never whole files)."
)
DRIVE_PURPOSE = (
    "Google Drive import: only the files you pick in Google's own window. This "
    "site never gets access to the rest of your Drive."
)


class Processor(BaseModel):
    name: str
    based_in: str
    purpose: str


class LegalFacts(BaseModel):
    operator: str | None = None
    contact_email: str | None = None
    country: str | None = None
    hosting: str | None = None
    processors: list[Processor] = []
    web_search: bool = False
    drive_import: bool = False
    # How long things are kept, in plain numbers the pages print.
    trace_minutes: int = 60
    backup_days: int = 30


def _providers(node: Any, path: str = "") -> list[tuple[str, str]]:
    """Every (path, provider) in a settings tree."""
    found: list[tuple[str, str]] = []
    if isinstance(node, BaseModel):
        for name in type(node).model_fields:
            value = getattr(node, name, None)
            here = f"{path}.{name}" if path else name
            if name == "provider" and isinstance(value, str):
                found.append((path, value.strip().lower()))
            else:
                found.extend(_providers(value, here))
    elif isinstance(node, list | tuple):
        for i, item in enumerate(node):
            found.extend(_providers(item, f"{path}[{i}]"))
    elif isinstance(node, dict):
        for key, item in node.items():
            found.extend(_providers(item, f"{path}.{key}"))
    return found


def legal_facts(settings, secrets) -> LegalFacts:
    processors: dict[str, Processor] = {}

    def add(name: str, based_in: str, purpose: str) -> None:
        if name in processors:
            if purpose not in processors[name].purpose:
                processors[name].purpose += " " + purpose
            return
        processors[name] = Processor(name=name, based_in=based_in, purpose=purpose)

    for path, provider in _providers(settings):
        if provider in _LOCAL or provider not in _COMPANIES or not _usable(provider, secrets):
            continue
        company, based_in = _COMPANIES[provider]
        add(company, based_in, EMAIL_PURPOSE if path.endswith("email") else AI_PURPOSE)

    servers = getattr(getattr(settings, "mcp_client", None), "servers", None) or []
    for server in servers:
        host = (urlparse(str(getattr(server, "url", "") or "")).hostname or "").lower()
        if not host:
            continue
        known = next((v for k, v in _KNOWN_HOSTS.items() if host == k or host.endswith("." + k)),
                     None)
        name, based_in = known or (host, "—")
        add(name, based_in, SEARCH_PURPOSE)

    drive = bool(secrets.drive_client_id and secrets.drive_api_key and secrets.drive_app_id)
    if drive:
        add("Google", "United States", DRIVE_PURPOSE)

    trace_ttl = getattr(getattr(settings, "trace", None), "ttl_seconds", None)
    return LegalFacts(
        operator=(secrets.legal_operator or "").strip() or None,
        contact_email=(secrets.legal_contact_email or "").strip() or None,
        country=(secrets.legal_country or "").strip() or None,
        hosting=(secrets.legal_hosting or "").strip() or None,
        processors=list(processors.values()),
        web_search=bool(servers),
        drive_import=drive,
        trace_minutes=max(1, int(trace_ttl) // 60) if isinstance(trace_ttl, int) else 60,
    )


__all__ = ["LegalFacts", "Processor", "legal_facts"]
