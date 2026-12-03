"""One bounded Resend request. Scheduling belongs to the outbox worker."""

import asyncio
from dataclasses import dataclass

import httpx


@dataclass(frozen=True)
class SendResult:
    outcome: str
    provider_id: str | None = None
    retry_after: int = 0


class Resend:
    def __init__(self, api_key: str, transport=None):
        self.api_key = api_key
        self.transport = transport

    def send(self, key: str, payload: str) -> SendResult:
        return asyncio.run(self._send(key, payload))

    async def _send(self, key, payload):
        try:
            async with asyncio.timeout(5), httpx.AsyncClient(transport=self.transport, timeout=5) as client:
                response = await client.post("https://api.resend.com/emails",
                    headers={"Authorization": f"Bearer {self.api_key}", "Idempotency-Key": key,
                             "Content-Type": "application/json"}, content=payload.encode())
        except (TimeoutError, httpx.TransportError):
            return SendResult("ambiguous")
        try:
            body = response.json()
        except ValueError:
            body = {}
        body = body if isinstance(body, dict) else {}
        if response.is_success:
            reference = body.get("id")
            if isinstance(reference, str) and reference:
                return SendResult("accepted", reference)
            return SendResult("ambiguous")
        if response.status_code >= 500 or response.status_code == 408:
            return SendResult("ambiguous")
        if body.get("name") == "invalid_idempotent_request":
            return SendResult("uncertain")
        if body.get("name") == "concurrent_idempotent_requests":
            return SendResult("ambiguous")
        if response.status_code == 429 and body.get("name") not in ("monthly_quota_exceeded", "daily_quota_exceeded"):
            value = response.headers.get("Retry-After", "")
            delay = 0
            if value.isascii() and value.isdigit():
                digits = value.lstrip("0") or "0"
                delay = min(int(digits), 86400) if len(digits) <= 5 else 86400
            return SendResult("retry", retry_after=delay)
        return SendResult("failed")
