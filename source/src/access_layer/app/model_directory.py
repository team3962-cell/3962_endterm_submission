"""Models each provider's own API offers, taken from the providers' documentation.

Purpose:
    The settings page lists these for the Normal API (the provider's own endpoint) when no API key is
    set yet; with a key, the provider's live ``/models`` list (model_catalog.list_provider_models)
    replaces them. Ids are the provider's own API ids, not OpenRouter ids.

Sources (read 30 Nov 2026; models the pages mark "shut down" or retired are left out):
    - Google:    https://ai.google.dev/gemini-api/docs/models
    - OpenAI:    https://developers.openai.com/api/docs/models/all
    - Anthropic: https://platform.claude.com/docs/en/about-claude/models/overview
                 https://platform.claude.com/docs/en/about-claude/model-deprecations
    - xAI:       https://docs.x.ai/developers/models

Only text chat models the planner can use are listed. Image, video, audio, speech, music, embedding,
moderation and agent-only models are left out, and so are deprecated models (see DEPRECATED, which
also filters the providers' live lists).

Each entry: (id, display name, category, status). category is "chat". status is the page's own
label: "stable", "preview", "legacy", or "" when the page gives none.
"""
from __future__ import annotations

import re
from typing import Any

CHECKED_ON = "2026-11-30"

SOURCES: dict[str, tuple[str, ...]] = {
    "gemini": ("https://ai.google.dev/gemini-api/docs/models",),
    "openai": ("https://developers.openai.com/api/docs/models/all",),
    "anthropic": (
        "https://platform.claude.com/docs/en/about-claude/models/overview",
        "https://platform.claude.com/docs/en/about-claude/model-deprecations",
    ),
    "xai": ("https://docs.x.ai/developers/models",),
}

_Entry = tuple[str, str, str, str]

DOCUMENTED_MODELS: dict[str, tuple[_Entry, ...]] = {
    "gemini": (
        ("gemini-4-argon", "Gemini 4 Argon", "chat", ""),
        ("gemini-4-neon", "Gemini 4 Neon", "chat", ""),
        ("gemini-4-carbon", "Gemini 4 Carbon", "chat", ""),
        ("gemini-4-hydrogen", "Gemini 4 Hydrogen", "chat", ""),
        ("gemini-3.8-flash", "Gemini 3.8 Flash", "chat", "stable"),
        ("gemini-3.6-flash", "Gemini 3.6 Flash", "chat", "stable"),
        ("gemini-3.5-flash-lite", "Gemini 3.5 Flash-Lite", "chat", "stable"),
        ("gemini-3.1-flash-lite", "Gemini 3.1 Flash-Lite", "chat", "stable"),
        ("gemini-3.1-pro-preview", "Gemini 3.1 Pro", "chat", "preview"),
        ("gemini-3-flash-preview", "Gemini 3 Flash", "chat", "preview"),
        ("gemini-2.5-flash-lite", "Gemini 2.5 Flash-Lite", "chat", ""),
    ),
    "openai": (
        ("gpt-6.2-astra", "GPT-6.2 Astra", "chat", "stable"),
        ("gpt-6.2-sol", "GPT-6.2 Sol", "chat", "stable"),
        ("gpt-6.1-terra", "GPT-6.1 Terra", "chat", "stable"),
        ("gpt-6-luna", "GPT-6 Luna", "chat", "stable"),
        ("gpt-6.1-sol", "GPT-6.1 Sol", "chat", "legacy"),
        ("gpt-6-astra", "GPT-6 Astra", "chat", "legacy"),
        ("gpt-6-sol", "GPT-6 Sol", "chat", "legacy"),
        ("gpt-5.6-sol", "GPT-5.6 Sol", "chat", "legacy"),
        ("gpt-5.6-terra", "GPT-5.6 Terra", "chat", "legacy"),
        ("gpt-5.6-luna", "GPT-5.6 Luna", "chat", "legacy"),
        ("gpt-5.5", "GPT-5.5", "chat", "legacy"),
        ("gpt-5.5-pro", "GPT-5.5 Pro", "chat", "legacy"),
        ("gpt-5.4", "GPT-5.4", "chat", "legacy"),
        ("gpt-5.4-pro", "GPT-5.4 Pro", "chat", "legacy"),
        ("gpt-5.4-mini", "GPT-5.4 mini", "chat", "legacy"),
        ("gpt-5.2", "GPT-5.2", "chat", "legacy"),
        ("gpt-5.2-pro", "GPT-5.2 Pro", "chat", "legacy"),
        ("gpt-oss-120b", "gpt-oss-120b", "chat", "stable"),
        ("gpt-oss-20b", "gpt-oss-20b", "chat", "stable"),
    ),
    "anthropic": (
        ("claude-fable-5-2", "Claude Fable 5.2", "chat", "stable"),
        ("claude-opus-5-5", "Claude Opus 5.5", "chat", "stable"),
        ("claude-sonnet-5-5", "Claude Sonnet 5.5", "chat", "stable"),
        ("claude-haiku-5-5", "Claude Haiku 5.5", "chat", "stable"),
        ("claude-fable-5-1", "Claude Fable 5.1", "chat", "legacy"),
        ("claude-fable-5", "Claude Fable 5", "chat", "legacy"),
        ("claude-opus-5", "Claude Opus 5", "chat", "legacy"),
        ("claude-sonnet-5", "Claude Sonnet 5", "chat", "legacy"),
        ("claude-opus-4-8", "Claude Opus 4.8", "chat", "legacy"),
        ("claude-opus-4-7", "Claude Opus 4.7", "chat", "legacy"),
        ("claude-opus-4-6", "Claude Opus 4.6", "chat", "legacy"),
        ("claude-sonnet-4-6", "Claude Sonnet 4.6", "chat", "legacy"),
        ("claude-haiku-4-5-20251001", "Claude Haiku 4.5", "chat", "legacy"),
        ("claude-mythos-5-2", "Claude Mythos 5.2 (verified orgs only)", "chat", "stable"),
        ("claude-mythos-5-1", "Claude Mythos 5.1 (verified orgs only)", "chat", "legacy"),
        ("claude-mythos-5", "Claude Mythos 5 (verified orgs only)", "chat", "legacy"),
    ),
    "xai": (
        ("grok-4.7", "Grok 4.7", "chat", "stable"),
        ("grok-4.6", "Grok 4.6", "chat", "stable"),
        ("grok-4.5", "Grok 4.5", "chat", "stable"),
        ("grok-4.3", "Grok 4.3", "chat", "stable"),
        ("grok-4.20-0309-reasoning", "Grok 4.20 Reasoning", "chat", "stable"),
        ("grok-4.20-0309-non-reasoning", "Grok 4.20 Non-Reasoning", "chat", "stable"),
        ("grok-4.20-multi-agent-0309", "Grok 4.20 Multi-Agent", "chat", "stable"),
    ),
}


# Deprecated on the docs pages (still served for now, being retired): never offered.
DEPRECATED: dict[str, frozenset[str]] = {
    "gemini": frozenset({'gemini-2.5-flash', 'gemini-2.5-pro'}),
    "openai": frozenset({'gpt-5.4-nano', 'gpt-5.3-codex', 'gpt-5.1', 'gpt-5', 'gpt-5-mini', 'gpt-5-nano', 'gpt-5-pro', 'o3-pro', 'o3', 'gpt-4.1', 'gpt-4.1-mini', 'gpt-4o', 'gpt-4o-mini', 'gpt-image-2', 'gpt-image-1.5', 'gpt-image-1-mini'}),
    "anthropic": frozenset({'claude-opus-4-5-20251101', 'claude-opus-4-5', 'claude-sonnet-4-5-20250929', 'claude-sonnet-4-5'}),
    "xai": frozenset({'grok-voice-2.0'}),
}


def documented_models(provider: str) -> list[dict[str, Any]]:
    """The documented models for ``provider`` in page order: [{id, label, category, status, source}]."""
    return [
        {
            "id": mid,
            "label": label,
            "created": None,
            "category": category,
            "status": status,
            "source": "docs",
            "efforts": effort_levels(provider, mid),
        }
        for mid, label, category, status in DOCUMENTED_MODELS.get(provider, ())
    ]


# reasoning_effort values each provider's OpenAI-compatible chat endpoint accepts (read 30 Nov 2026):
#   Gemini: https://ai.google.dev/gemini-api/docs/openai  (low/medium/high; minimal on 3.x Flash and
#           Flash-Lite except gemini-3.8-flash (thinking page, 4 Dec); xhigh only on gemini-4-neon and gemini-4-hydrogen; none only on 2.5 Flash models)
#   OpenAI: https://developers.openai.com/api/docs/guides/reasoning  (none..max; GPT-6 Astra, 6.2 Astra
#           and 6.2 Sol reject none; 6.1 Sol rejects none and minimal; gpt-oss: low/medium/high)
#   xAI:    https://docs.x.ai/docs/guides/reasoning  (4.7 and 4.6: low..xhigh; 4.5: low..high;
#           4.3: none/low/medium; the 4.20 models take none)
#   Anthropic: https://platform.claude.com/docs/en/api/openai-sdk  (reasoning_effort is ignored, so none)
def effort_levels(provider: str, model: str) -> list[str]:
    """reasoning_effort values ``model`` accepts on ``provider``'s chat endpoint; [] = not supported."""
    m = model.strip().lower()
    if provider == "gemini":
        if m.startswith("gemini-2.5"):
            return ["none", "low", "medium", "high"] if "flash" in m else ["low", "medium", "high"]
        levels = ["low", "medium", "high"]
        # minimal: 3.x Flash and Flash-Lite, but not gemini-3.8-flash (Google's thinking page, read 4 Dec 2026;
        # the API answers HTTP 400 to minimal there).
        if m.startswith("gemini-3") and "flash" in m and not m.startswith("gemini-3.8-flash"):
            levels = ["minimal", *levels]
        if m in ("gemini-4-neon", "gemini-4-hydrogen"):
            levels = [*levels, "xhigh"]
        return levels if m.startswith("gemini-") else []
    if provider == "openai":
        if m.startswith("gpt-oss"):
            return ["low", "medium", "high"]
        if not (m.startswith("gpt-5") or m.startswith("gpt-6") or re.match(r"o\d", m)):
            return []
        levels = ["none", "minimal", "low", "medium", "high", "xhigh", "max"]
        if m in ("gpt-6-astra", "gpt-6.2-astra", "gpt-6.2-sol") or m.startswith(("gpt-6-astra", "gpt-6.2-")):
            levels.remove("none")
        if m.startswith("gpt-6.1-sol"):
            levels = [v for v in levels if v not in ("none", "minimal")]
        return levels
    if provider == "xai":
        if m.startswith(("grok-4.7", "grok-4.6")):
            return ["low", "medium", "high", "xhigh"]
        if m.startswith("grok-4.5"):
            return ["low", "medium", "high"]
        if m.startswith("grok-4.3"):
            return ["none", "low", "medium"]
        return []
    return []
