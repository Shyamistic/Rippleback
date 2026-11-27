"""Mailpit SMTP client and read-only HTTP API helpers."""

from __future__ import annotations

import json
import smtplib
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Any, cast


class MailSinkError(Exception):
    """The mail sink rejected or could not receive a message."""


@dataclass
class MailpitClient:
    """Send mail to Mailpit over SMTP and inspect it through Mailpit's HTTP API."""

    smtp_host: str = "localhost"
    smtp_port: int = 1025
    api_url: str = "http://localhost:8025"
    sender: str = "rippleback@localhost"
    timeout: float = 5.0

    def send(self, to: str, subject: str, body: str) -> str:
        """Deliver one message to Mailpit and return its generated message id."""

        if not to.strip() or "@" not in to:
            raise MailSinkError("to must be an email address")
        if not subject:
            raise MailSinkError("subject is required")
        message_id = f"<{uuid.uuid4().hex}@rippleback>"
        message = EmailMessage()
        message["From"] = self.sender
        message["To"] = to
        message["Subject"] = subject
        message["Message-ID"] = message_id
        message.set_content(body)
        try:
            with smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=self.timeout) as smtp:
                smtp.send_message(message)
        except (OSError, smtplib.SMTPException) as error:
            raise MailSinkError(f"mail sink request failed: {error}") from error
        return message_id

    def messages(self) -> list[dict[str, Any]]:
        """List messages currently held by Mailpit through its API."""

        body = self._api_request("GET", "/api/v1/messages")
        messages = body.get("messages")
        if not isinstance(messages, list):
            raise MailSinkError("Mailpit returned an invalid messages response")
        return [cast(dict[str, Any], message) for message in messages if isinstance(message, dict)]

    def clear(self) -> None:
        """Delete all messages through Mailpit's test API."""

        self._api_request("DELETE", "/api/v1/messages")

    def _api_request(self, method: str, path: str) -> dict[str, Any]:
        request = urllib.request.Request(
            self.api_url.rstrip("/") + path,
            headers={"Accept": "application/json"},
            method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
        except (OSError, urllib.error.URLError) as error:
            raise MailSinkError(f"Mailpit API request failed: {error}") from error
        if not raw:
            return {}
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            if method == "DELETE":
                return {}
            raise MailSinkError("Mailpit returned invalid JSON") from error
        if not isinstance(body, dict):
            raise MailSinkError("Mailpit returned a non-object JSON response")
        return cast(dict[str, Any], body)
