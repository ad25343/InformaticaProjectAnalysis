"""
Webhook notification module.

Fires HMAC-SHA256-signed HTTP POST requests to WEBHOOK_URL at job lifecycle events.
All calls are best-effort — failures are logged but never raised.

Events:
    analysis_started, analysis_complete, analysis_failed,
    review_approved, review_rejected

Usage:
    from app.backend.notifier import notify
    await notify("analysis_complete", {"job_id": "abc123", "project_name": "FirstBank"})
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
from datetime import datetime, timezone

import httpx

from app.backend.config import settings

logger = logging.getLogger(__name__)


async def notify(event: str, payload: dict) -> None:
    """
    POST a signed event notification to settings.webhook_url.
    No-op if webhook_url is empty.
    """
    if not settings.webhook_url:
        return

    body = json.dumps({
        "event": event,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "data": payload,
    }, separators=(",", ":")).encode("utf-8")

    headers = {"Content-Type": "application/json"}

    if settings.webhook_secret:
        sig = hmac.new(
            settings.webhook_secret.encode("utf-8"),
            body,
            hashlib.sha256,
        ).hexdigest()
        headers["X-Signature"] = f"sha256={sig}"

    try:
        async with httpx.AsyncClient(timeout=settings.webhook_timeout_secs) as client:
            resp = await client.post(settings.webhook_url, content=body, headers=headers)
            resp.raise_for_status()
            logger.debug("Webhook: %s → %s %d", event, settings.webhook_url, resp.status_code)
    except Exception as exc:
        logger.warning("Webhook notification failed (event=%s): %s", event, exc)
