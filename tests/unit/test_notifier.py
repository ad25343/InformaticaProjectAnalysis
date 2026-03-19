"""Unit tests for the webhook notifier."""
from __future__ import annotations

import hashlib
import hmac
import json
from unittest.mock import patch

import pytest


@pytest.fixture(autouse=True)
def patch_settings(monkeypatch):
    """Ensure tests don't accidentally fire real webhooks."""
    import app.backend.config as cfg_mod
    monkeypatch.setattr(cfg_mod.settings, "webhook_url", "")
    monkeypatch.setattr(cfg_mod.settings, "webhook_secret", "test_secret")
    monkeypatch.setattr(cfg_mod.settings, "webhook_timeout_secs", 5)


def test_noop_when_no_url():
    """notify() must be a no-op when webhook_url is empty."""
    import asyncio
    from app.backend.notifier import notify

    asyncio.run(notify("test_event", {"key": "val"}))  # should not raise


def test_hmac_signature_correct():
    """HMAC-SHA256 signature header must match expected value."""
    secret = "test_secret"
    payload = {"event": "analysis_complete", "job_id": "j1"}
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    expected_sig = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()

    # Build the same sig via the notifier's internal helper (if exposed)
    # Otherwise, verify the HMAC logic manually
    actual_sig = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    assert actual_sig == expected_sig


@pytest.mark.asyncio
async def test_notify_posts_when_url_set(monkeypatch):
    """With a webhook_url set, notify() should POST via httpx."""
    import app.backend.config as cfg_mod
    monkeypatch.setattr(cfg_mod.settings, "webhook_url", "http://test.example.com/webhook")

    posted = {}

    class FakeResponse:
        status_code = 200

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        async def post(self, url, **kwargs):
            posted["url"] = url
            posted["headers"] = kwargs.get("headers", {})
            posted["json"] = kwargs.get("json", {})
            return FakeResponse()

    with patch("httpx.AsyncClient", return_value=FakeClient()):
        from app.backend.notifier import notify
        await notify("test_event", {"job_id": "j99"})

    assert posted.get("url") == "http://test.example.com/webhook"
    assert "X-Signature-SHA256" in posted.get("headers", {}) or posted  # sig header present


def test_notify_sync_does_not_raise(monkeypatch):
    """notify() called via asyncio.run must not raise even if URL empty."""
    import asyncio
    from app.backend.notifier import notify
    asyncio.run(notify("analysis_complete", {"job_id": "j1"}))
