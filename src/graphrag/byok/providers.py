"""The providers a user can bring their own key for.

All of them speak the OpenAI chat-completions protocol, which is what lets one
client serve every entry: Anthropic and Google both run an OpenAI-compatible
endpoint beside their native APIs, and the rest were built that way. "Other"
takes any base URL, for a provider not listed or a self-hosted gateway.

A consumer subscription (ChatGPT Plus, Claude Pro) is not an API key and cannot
be used here — those are billed per seat, not per call. The way to put a
subscription to work on this service is the other direction: connect the
service to the assistant as an MCP connector (see `graphrag.mcp`).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ProviderPreset:
    id: str
    label: str
    base_url: str  # "" means the user supplies one
    example_model: str = ""
    note: str = ""


CUSTOM = "custom"

PRESETS: tuple[ProviderPreset, ...] = (
    ProviderPreset("openai", "OpenAI", "https://api.openai.com/v1"),
    ProviderPreset(
        "anthropic", "Anthropic (Claude)", "https://api.anthropic.com/v1/",
        example_model="claude-sonnet-5-6",
        note="Uses Anthropic's OpenAI-compatible endpoint.",
    ),
    ProviderPreset(
        "gemini", "Google Gemini",
        "https://generativelanguage.googleapis.com/v1beta/openai/",
        note="Uses Gemini's OpenAI-compatible endpoint.",
    ),
    ProviderPreset(
        "deepinfra", "DeepInfra", "https://api.deepinfra.com/v1/openai",
        example_model="deepseek-ai/DeepSeek-V4-Flash",
    ),
    ProviderPreset(
        "deepseek", "DeepSeek", "https://api.deepseek.com/v1",
        example_model="deepseek-v4-flash",
    ),
    ProviderPreset("openrouter", "OpenRouter", "https://openrouter.ai/api/v1"),
    ProviderPreset("groq", "Groq", "https://api.groq.com/openai/v1"),
    ProviderPreset("together", "Together AI", "https://api.together.xyz/v1"),
    ProviderPreset("mistral", "Mistral", "https://api.mistral.ai/v1"),
    ProviderPreset(
        CUSTOM, "Other (OpenAI-compatible)", "",
        note="Any endpoint that speaks the OpenAI chat-completions API over HTTPS.",
    ),
)

_BY_ID = {p.id: p for p in PRESETS}


def preset(provider_id: str) -> ProviderPreset | None:
    return _BY_ID.get(provider_id)


__all__ = ["CUSTOM", "PRESETS", "ProviderPreset", "preset"]
