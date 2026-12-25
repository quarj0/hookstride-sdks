"""Send Hookstride events and authenticate signed webhook deliveries."""

from __future__ import annotations

import hmac
import json
import math
import re
import time
from dataclasses import dataclass
from http.client import HTTPSConnection
from typing import TypeAlias, TypedDict, cast
from urllib.parse import urlsplit

__all__ = ["DeliveryEnvelope", "Hookstride", "HookstrideError", "Json",
           "SendResult", "verify_delivery", "verify_signature"]

# Keep the SDK importable on Python 3.11, which has no `type` statement.
Json: TypeAlias = "None | bool | int | float | str | list[Json] | dict[str, Json]"  # noqa: UP040


class DeliveryEnvelope(TypedDict):
    id: str
    type: str
    created_at: str
    data: Json


@dataclass(frozen=True, slots=True)
class SendResult:
    event: dict[str, Json]
    created: bool


class HookstrideError(Exception):
    """A non-success event response; status is the HTTP status code."""

    def __init__(self, status: int) -> None:
        self.status = status
        super().__init__(f"Hookstride event request failed (HTTP {status}).")


class Hookstride:
    """Synchronous client for the Hookstride project delivery API."""

    def __init__(self, api_key: str, *, base_url: str = "https://api.hookstride.com",
                 timeout: float = 15.0) -> None:
        if not isinstance(api_key, str) or not re.fullmatch(r"[\x21-\x7e]+", api_key):
            raise ValueError("A project delivery API key is required.")
        if any(ord(ch) < 33 or ord(ch) == 127 for ch in base_url):
            raise ValueError("base_url must be an HTTPS origin.")
        url = urlsplit(base_url)
        if (url.scheme != "https" or not url.hostname or url.username is not None
                or url.password is not None or url.path not in ("", "/")
                or "?" in base_url or "#" in base_url):
            raise ValueError("base_url must be an HTTPS origin without credentials or a path.")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be finite and positive.")
        self._api_key = api_key
        self._host = url.hostname
        self._port = url.port
        self._timeout = timeout

    def send_event(self, *, endpoint: str, event_type: str, payload: Json,
                   idempotency_key: str) -> SendResult:
        """Send one event; reuse the same key and data after an uncertain request."""
        if (not isinstance(idempotency_key, str)
                or not re.fullmatch(r"[\x21-\x7e]{1,255}", idempotency_key)):
            raise ValueError(
                "Idempotency key must be 1–255 printable ASCII characters without spaces."
            )
        if (not isinstance(endpoint, str) or not endpoint
                or not isinstance(event_type, str)
                or not re.fullmatch(r"[\x20-\x7e]{1,160}", event_type)):
            raise ValueError("A destination ID and printable event type are required.")
        body = json.dumps(
            {"endpoint": endpoint, "event_type": event_type, "payload": payload},
            allow_nan=False,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        connection = HTTPSConnection(self._host, port=self._port, timeout=self._timeout)
        try:
            connection.request("POST", "/api/v2/events/", body, {
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
                "Idempotency-Key": idempotency_key,
                "X-Hookstride-Accept-Held-Events": "1",
            })
            response = connection.getresponse()
            if response.status not in (200, 201, 202):
                raise HookstrideError(response.status)
            event = json.loads(response.read())
            if (not isinstance(event, dict) or not isinstance(event.get("id"), str)
                    or not isinstance(event.get("status"), str)):
                raise ValueError("Hookstride returned an invalid event response.")
            hold_status = event["status"] in ("held_for_credits", "expired_for_credits")
            if (response.status == 202 and event["status"] != "held_for_credits") or (
                hold_status and (not isinstance(event.get("credit_hold_expires_at"), str)
                                 or not event["credit_hold_expires_at"])
            ):
                raise ValueError("Hookstride returned an invalid credit-hold response.")
            return SendResult(event=event, created=response.status in (201, 202))
        finally:
            connection.close()


def verify_signature(*, body: bytes, timestamp: str | None, signature: str | None,
                     signing_secret: str, tolerance_seconds: int = 300,
                     now_seconds: int | None = None) -> bool:
    """Check HMAC and freshness on the original bytes; headers are not authenticated."""
    now = int(time.time()) if now_seconds is None else now_seconds
    if (not isinstance(body, bytes) or not isinstance(timestamp, str)
            or not re.fullmatch(r"(?:0|[1-9][0-9]{0,15})", timestamp)
            or not isinstance(signature, str)
            or not re.fullmatch(r"v1=[0-9a-fA-F]{64}", signature)
            or not isinstance(signing_secret, str) or not signing_secret
            or type(now) is not int or not 0 <= now <= 2**53 - 1
            or type(tolerance_seconds) is not int or not 0 <= tolerance_seconds <= 2**53 - 1):
        return False
    seconds = int(timestamp)
    if seconds > 2**53 - 1 or abs(now - seconds) > tolerance_seconds:
        return False
    try:
        mac = hmac.new(signing_secret.encode("utf-8"), timestamp.encode("ascii") + b".", "sha256")
    except UnicodeEncodeError:
        return False
    mac.update(body)
    return hmac.compare_digest(mac.digest(), bytes.fromhex(signature[3:]))


def verify_delivery(*, body: bytes, timestamp: str | None, signature: str | None,
                    signing_secret: str, webhook_id: str | None,
                    tolerance_seconds: int = 300,
                    now_seconds: int | None = None) -> DeliveryEnvelope | None:
    """Return the authenticated default envelope only if its ID matches the header."""
    if not verify_signature(body=body, timestamp=timestamp, signature=signature,
                            signing_secret=signing_secret,
                            tolerance_seconds=tolerance_seconds, now_seconds=now_seconds):
        return None
    try:
        event = json.loads(body.decode("utf-8"))
    except (ValueError, RecursionError):
        return None
    if (not isinstance(event, dict) or not isinstance(event.get("id"), str)
            or not event["id"] or event["id"] != webhook_id
            or not isinstance(event.get("type"), str) or not event["type"]
            or not isinstance(event.get("created_at"), str) or "data" not in event):
        return None
    return cast(DeliveryEnvelope, event)
