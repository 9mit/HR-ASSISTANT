import asyncio
import logging
import re
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import Optional

import aiosmtplib
import httpx
from sqlalchemy.orm import Session

from .models import Email
from .settings import settings

logger = logging.getLogger(__name__)


def _strip_header_injection(value: Optional[str]) -> str:
    """Remove CR/LF/control chars to guard against email header injection."""
    if not value:
        return ""
    return re.sub(r"[\r\n\x00]+", " ", value).strip()


class EmailService:
    @property
    def use_resend(self) -> bool:
        return bool((settings.RESEND_API_KEY or "").strip())

    @property
    def use_smtp(self) -> bool:
        return bool(
            (settings.SMTP_SERVER or "").strip()
            and (settings.SMTP_USERNAME or "").strip()
            and (settings.SMTP_PASSWORD or "").strip()
        )

    @property
    def provider_name(self) -> str:
        if self.use_resend:
            return "resend"
        if self.use_smtp:
            return "smtp"
        return "none"

    @property
    def from_address(self) -> Optional[str]:
        if self.use_resend:
            return settings.PLATFORM_FROM_EMAIL
        if self.use_smtp:
            return settings.SMTP_FROM_EMAIL or settings.SMTP_USERNAME
        return None

    @property
    def is_configured(self) -> bool:
        """True when a real outbound email provider is configured."""
        return self.use_resend or self.use_smtp

    def _format_from_header(self, base_from: str, sender_name: Optional[str]) -> str:
        clean_name = _strip_header_injection(sender_name).replace('"', "").replace("<", "").replace(">", "")
        if not clean_name:
            return base_from
        # Extract raw email if base_from is "Name <addr@domain>"
        addr_match = re.search(r"<([^>]+)>", base_from)
        email_addr = addr_match.group(1).strip() if addr_match else base_from.strip()
        return f"{clean_name} via TalentLens <{email_addr}>"

    async def send_email(
        self,
        candidate_id: int,
        recipient_email: str,
        subject: str,
        body: str,
        email_type: str,
        db: Session,
        *,
        reply_to: Optional[str] = None,
        sender_name: Optional[str] = None,
        commit: bool = False,
    ) -> Optional[Email]:
        """Send an email using configured backend (Resend or SMTP). Caller owns commit by default."""
        clean_recipient = _strip_header_injection(recipient_email)
        clean_subject = _strip_header_injection(subject)
        clean_reply_to = _strip_header_injection(reply_to) or None

        if not clean_recipient:
            logger.warning("No recipient email for candidate %s", candidate_id)
            return None

        email_record = Email(
            candidate_id=candidate_id,
            recipient_email=clean_recipient,
            subject=clean_subject,
            body=body,
            email_type=email_type,
            status="queued",
        )
        db.add(email_record)
        db.flush()

        try:
            if self.use_resend:
                await self._send_via_resend(
                    clean_recipient, clean_subject, body, reply_to=clean_reply_to, sender_name=sender_name
                )
                email_record.status = "sent"
                email_record.sent_at = datetime.now(timezone.utc)
            elif self.use_smtp:
                await self._send_via_smtp(
                    clean_recipient, clean_subject, body, reply_to=clean_reply_to, sender_name=sender_name
                )
                email_record.status = "sent"
                email_record.sent_at = datetime.now(timezone.utc)
            else:
                logger.info("Email provider not configured; saving draft for %s", clean_recipient)
                email_record.status = "draft"
        except Exception as e:
            logger.error("Failed to send email to %s: %s", clean_recipient, str(e))
            email_record.status = "failed"
            email_record.error_message = str(e)
        finally:
            db.flush()
            if commit:
                db.commit()

        return email_record

    async def _send_via_smtp(
        self,
        recipient: str,
        subject: str,
        body: str,
        *,
        reply_to: Optional[str] = None,
        sender_name: Optional[str] = None,
    ):
        message = EmailMessage()
        base_from = settings.SMTP_FROM_EMAIL or settings.SMTP_USERNAME
        message["From"] = self._format_from_header(base_from, sender_name)
        message["To"] = recipient
        message["Subject"] = subject
        if reply_to:
            message["Reply-To"] = reply_to
        message.set_content(body)

        await asyncio.wait_for(
            aiosmtplib.send(
                message,
                hostname=settings.SMTP_SERVER,
                port=settings.SMTP_PORT,
                username=settings.SMTP_USERNAME,
                password=settings.SMTP_PASSWORD,
                use_tls=(settings.SMTP_PORT == 465),
                start_tls=(settings.SMTP_PORT == 587),
                timeout=10.0,
            ),
            timeout=12.0,
        )

    async def _send_via_resend(
        self,
        recipient: str,
        subject: str,
        body: str,
        *,
        reply_to: Optional[str] = None,
        sender_name: Optional[str] = None,
    ):
        url = "https://api.resend.com/emails"
        headers = {
            "Authorization": f"Bearer {settings.RESEND_API_KEY}",
            "Content-Type": "application/json",
        }
        payload: dict[str, object] = {
            "from": self._format_from_header(settings.PLATFORM_FROM_EMAIL, sender_name),
            "to": [recipient],
            "subject": subject,
            "text": body,
        }
        if reply_to:
            payload["reply_to"] = reply_to

        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(url, json=payload, headers=headers)
            response.raise_for_status()


email_service = EmailService()
