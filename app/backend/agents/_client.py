"""
Shared Anthropic client factory.

All agents MUST construct their AsyncAnthropic client through make_client()
so that the per-call timeout is applied consistently from config.  Direct
`anthropic.AsyncAnthropic(api_key=...)` calls bypass the timeout and allow
the pipeline to hang indefinitely if the Anthropic API becomes unresponsive.

Usage:
    from app.backend.agents._client import make_client
    client = make_client()
"""
from __future__ import annotations

import anthropic

from app.backend.config import settings


def make_client() -> anthropic.AsyncAnthropic:
    """Return a configured AsyncAnthropic client with a hard per-call timeout."""
    return anthropic.AsyncAnthropic(
        api_key=settings.anthropic_api_key,
        timeout=float(settings.agent_timeout_secs),
    )


def make_sync_client() -> anthropic.Anthropic:
    """Return a configured synchronous Anthropic client with a hard per-call timeout."""
    return anthropic.Anthropic(
        api_key=settings.anthropic_api_key,
        timeout=float(settings.agent_timeout_secs),
    )
