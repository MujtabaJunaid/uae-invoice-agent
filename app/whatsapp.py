"""The small part of the WhatsApp Cloud API we need."""

import hashlib
import hmac
import logging

import httpx

log = logging.getLogger("whatsapp")
MAX_FILE = 16 * 1024 * 1024
REMINDER_TEMPLATE = "invoice_info_needed"


def signed_by_meta(secret: str, body: bytes, header: str | None) -> bool:
    """Meta signs every webhook. Without this check anybody who finds the URL could send us fake invoices."""
    if not secret or not header:
        return False
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header)


def messages_in(payload: dict, phone_number_id: str) -> list[dict]:
    """Pull the messages out of a webhook. Delivery receipts and other numbers are ignored."""
    out = []
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            if (value.get("metadata") or {}).get("phone_number_id") != phone_number_id:
                continue
            out += [m for m in value.get("messages") or [] if m.get("id") and m.get("from")]
    return out


class WhatsApp:
    def __init__(self, settings):
        self.base = f"{settings.wa_base_url.rstrip('/')}/{settings.wa_api_version}"
        self.number = settings.wa_phone_number_id
        self.headers = {"Authorization": f"Bearer {settings.wa_token}"}

    def _send(self, to: str, body: dict) -> None:
        body = {"messaging_product": "whatsapp", "to": to, **body}
        with httpx.Client(timeout=30) as http:
            reply = http.post(f"{self.base}/{self.number}/messages", json=body, headers=self.headers)
        if reply.is_error:
            log.error("WhatsApp said no: %s %s", reply.status_code, reply.text[:300])
        reply.raise_for_status()

    def text(self, to: str, text: str) -> None:
        self._send(to, {"type": "text", "text": {"body": text[:4096], "preview_url": False}})

    def reminder(self, to: str, lang: str, name: str, number: str) -> None:
        """After 24 hours of silence only an approved template is allowed."""
        values = [{"type": "text", "text": v} for v in (name, number or "-")]
        self._send(to, {"type": "template", "template": {
            "name": REMINDER_TEMPLATE, "language": {"code": lang},
            "components": [{"type": "body", "parameters": values}]}})

    def download(self, media_id: str) -> tuple[bytes, str]:
        with httpx.Client(timeout=60, follow_redirects=True) as http:
            info = http.get(f"{self.base}/{media_id}", headers=self.headers)
            info.raise_for_status()
            info = info.json()
            if int(info.get("file_size") or 0) > MAX_FILE:
                raise ValueError("file is too big")
            file = http.get(info["url"], headers=self.headers)
            file.raise_for_status()
        return file.content, info.get("mime_type", "")
