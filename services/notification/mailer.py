"""Email delivery. Failures are retried up to 3 times and never block in-app notifications.

Set SMTP_HOST (and usually SMTP_USER / SMTP_PASSWORD / SMTP_FROM) to send real mail.
Without SMTP_HOST the email is only written to the log.
"""
import logging
import os
import smtplib
import time
from concurrent.futures import ThreadPoolExecutor
from email.message import EmailMessage

log = logging.getLogger("mailer")

SMTP_HOST = os.getenv("SMTP_HOST")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD")
SMTP_FROM = os.getenv("SMTP_FROM", "blog@localhost")
SMTP_STARTTLS = os.getenv("SMTP_STARTTLS", "true").lower() != "false"
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")

_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="mail")


def _send(to: str, subject: str, body: str) -> None:
    if not SMTP_HOST:
        log.info("EMAIL (no SMTP configured) to=%s subject=%s", to, subject)
        return
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = SMTP_FROM, to, subject
    msg.set_content(body)
    for attempt in range(1, 4):
        try:
            with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=10) as smtp:
                if SMTP_STARTTLS:
                    smtp.starttls()
                if SMTP_USER:
                    smtp.login(SMTP_USER, SMTP_PASSWORD or "")
                smtp.send_message(msg)
            log.info("email sent to %s", to)
            return
        except Exception as exc:  # noqa: BLE001
            log.warning("email to %s failed (attempt %s/3): %s", to, attempt, exc)
            time.sleep(2 ** (attempt - 1))
    log.error("giving up on email to %s", to)


def send_async(to: str, message: str, link: str) -> None:
    body = f"{message}\n\n{PUBLIC_BASE_URL}{link}\n"
    _pool.submit(_send, to, message, body)
