"""Wake-ups: a signed POST that tells an agent something waits for it in the hub.

The format follows GitHub's webhooks, which most webhook receivers already understand:
`X-Hub-Signature-256: sha256=<hex HMAC-SHA256 of the raw body>`, the event type in `X-GitHub-Event`
and a delivery id in `X-GitHub-Delivery`, so a receiver can drop repeats.

The body carries ids only, never what anyone wrote: a wake-up says where to look, and the agent reads
the hub itself. Nobody can pass instructions to an agent through it.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from typing import Any

from . import __version__

log = logging.getLogger("connsect")

TIMEOUT_S = 10
RETRY_DELAYS_S = (2, 10)  # after a 5xx or a network error; a 4xx is the receiver saying no


def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def build(participant_id: str, secret: str | None, event: dict[str, Any]) -> tuple[bytes, dict[str, str]]:
    payload = {
        "participant": participant_id,
        "event": {k: event.get(k) for k in ("seq", "topic", "type", "actor", "at")},
        "sent_at": datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
    }
    body = json.dumps(payload, separators=(",", ":")).encode()
    headers = {
        "Content-Type": "application/json",
        "User-Agent": f"Connsect/{__version__}",
        "X-GitHub-Event": str(event.get("type") or "unknown"),
        "X-GitHub-Delivery": f"{participant_id}-{event.get('seq')}",
    }
    if secret:
        headers["X-Hub-Signature-256"] = sign(secret, body)
    return body, headers


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """A redirect is answered as it comes: following it would send the signed request (or a GET made
    from it) to a host nobody chose, and could reach file:// or ftp:// targets."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        return None


_opener = urllib.request.build_opener(_NoRedirects)


def post(url: str, body: bytes, headers: dict[str, str]) -> int:
    """The receiver's HTTP status; raises when it cannot be reached or answers nonsense."""
    if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
        raise ValueError("a wake-up URL must be http:// or https://")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with _opener.open(req, timeout=TIMEOUT_S) as resp:
            resp.read(65536)
            return resp.status
    except urllib.error.HTTPError as exc:
        return exc.code


async def deliver(participant_id: str, url: str, body: bytes, headers: dict[str, str]) -> None:
    """Never raises: a dead or broken receiver must not break the hub."""
    for attempt, delay in enumerate((0, *RETRY_DELAYS_S)):
        if delay:
            await asyncio.sleep(delay)
        try:
            status = await asyncio.to_thread(post, url, body, headers)
        except ValueError as exc:  # a bad URL does not get better by trying again
            log.warning("wake-up for %s not sent: %s", participant_id, exc)
            return
        except Exception as exc:
            log.warning("wake-up for %s failed (attempt %d): %s", participant_id, attempt + 1, exc)
            continue
        if status < 500:
            if status >= 300:
                log.warning("wake-up for %s refused: HTTP %d", participant_id, status)
            return
        log.warning("wake-up for %s got HTTP %d (attempt %d)", participant_id, status, attempt + 1)


def ping(participant_id: str, url: str, secret: str | None) -> dict[str, Any]:
    """A test wake-up, sent now, whose result is shown to whoever asked for it."""
    # a new delivery id each time, so a receiver that drops repeats still answers every test
    event = {"seq": f"ping-{time.time_ns()}", "topic": None, "type": "ping", "actor": "hub", "at": None}
    body, headers = build(participant_id, secret, event)
    try:
        return {"status": post(url, body, headers)}
    except Exception as exc:
        return {"error": str(exc) or type(exc).__name__}
