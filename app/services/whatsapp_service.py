"""
WhatsApp Cloud API (Meta) — send templates, verify webhooks, dispatch admin alerts.

Setup (one-time):
1. Meta Business -> WhatsApp Business -> add phone number
2. Create message templates (lead_received, booking_confirmed, payment_received) and get them approved
3. Grab Phone Number ID + Permanent Access Token
4. Set them in .env (WA_PHONE_NUMBER_ID, WA_ACCESS_TOKEN, WA_VERIFY_TOKEN, WA_ADMIN_NUMBERS)
"""
import hmac
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

import httpx
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from app.config import settings

logger = logging.getLogger(__name__)

WA_API = "https://graph.facebook.com/v24.0"


def _get_credentials() -> Optional[Tuple[str, str]]:
    """Return stripped (phone_number_id, access_token) when configured, else None."""
    phone_id = (settings.WA_PHONE_NUMBER_ID or "").strip()
    token = (settings.WA_ACCESS_TOKEN or "").strip()
    if not phone_id or not token:
        return None
    return phone_id, token


def _normalize_phone(phone: Optional[str]) -> str:
    """Meta wants digits only like 919999999999 — no +, spaces, or dashes."""
    digits = re.sub(r"\D", "", str(phone or ""))
    if not digits:
        return ""
    if len(digits) == 11 and digits.startswith("0"):
        digits = "91" + digits[1:]
    elif len(digits) == 10 and not digits.startswith("91"):
        digits = "91" + digits
    return digits


def _sanitize_param(value: Any) -> str:
    """Collapse newlines/tabs/extra spaces so Meta template parameters are not rejected."""
    return " ".join(str(value if value is not None else "").split())


def _is_retryable(exc: BaseException) -> bool:
    """Retry only transient network/timeout errors, HTTP 429, and HTTP 5xx."""
    if isinstance(exc, (httpx.TimeoutException, httpx.NetworkError)):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        return code == 429 or code >= 500
    return False


@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=2, max=10),
    retry=retry_if_exception(_is_retryable),
    reraise=True,
)
async def _post_with_retry(
    url: str,
    headers: Dict[str, str],
    payload: Dict[str, Any],
) -> Dict[str, Any]:
    async with httpx.AsyncClient(timeout=15.0) as client:
        r = await client.post(url, headers=headers, json=payload)
        if r.status_code >= 400:
            logger.error("WhatsApp API error %s: %s", r.status_code, r.text)
            r.raise_for_status()
        return r.json()


async def _send(payload: Dict[str, Any]) -> Dict[str, Any]:
    creds = _get_credentials()
    if not creds:
        logger.warning(
            "WhatsApp skipped (WA_PHONE_NUMBER_ID or WA_ACCESS_TOKEN not configured)"
        )
        return {"skipped": True, "reason": "not_configured"}

    if not payload.get("to"):
        logger.warning("WhatsApp skipped (missing or invalid recipient phone number)")
        return {"skipped": True, "reason": "invalid_recipient"}

    phone_id, token = creds
    url = f"{WA_API}/{phone_id}/messages"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    return await _post_with_retry(url, headers, payload)


async def send_text(to: str, body: str) -> Dict[str, Any]:
    """Simple session message (only works within the 24h customer-service window)."""
    if not _get_credentials():
        logger.warning(
            "WhatsApp skipped (WA_PHONE_NUMBER_ID or WA_ACCESS_TOKEN not configured)"
        )
        return {"skipped": True, "reason": "not_configured"}

    return await _send({
        "messaging_product": "whatsapp",
        "to": _normalize_phone(to),
        "type": "text",
        "text": {"body": body},
    })


async def send_template(
    to: str,
    template_name: str,
    language: str = "en",
    variables: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Pre-approved template — works outside the 24h window and is used for proactive messages."""
    if not _get_credentials():
        logger.warning(
            "WhatsApp skipped (WA_PHONE_NUMBER_ID or WA_ACCESS_TOKEN not configured)"
        )
        return {"skipped": True, "reason": "not_configured"}

    clean_template = (template_name or "").strip()
    if not clean_template:
        logger.warning("WhatsApp skipped (template_name is empty)")
        return {"skipped": True, "reason": "missing_template"}

    template_obj: Dict[str, Any] = {
        "name": clean_template,
        "language": {"code": language},
    }
    if variables:
        template_obj["components"] = [{
            "type": "body",
            "parameters": [
                {"type": "text", "text": _sanitize_param(v) or "-"}
                for v in variables
            ],
        }]

    payload = {
        "messaging_product": "whatsapp",
        "to": _normalize_phone(to),
        "type": "template",
        "template": template_obj,
    }
    return await _send(payload)


# ---------------- HIGH-LEVEL BUSINESS CALLS ----------------
async def notify_admins_new_lead(
    lead_name: str,
    lead_phone: str,
    trip: str,
    message: str,
) -> None:
    """Fire off a message to every admin number listed in WA_ADMIN_NUMBERS when a lead comes in."""
    if not _get_credentials():
        logger.warning(
            "Admin WhatsApp lead alert skipped (WA_PHONE_NUMBER_ID or WA_ACCESS_TOKEN not configured)"
        )
        return

    admins = settings.admin_wa_numbers
    if not admins:
        return

    clean_message = _sanitize_param(message)[:200] or "-"
    for admin in admins:
        try:
            await send_template(
                to=admin,
                template_name=settings.WA_TEMPLATE_LEAD_RECEIVED,
                variables=[lead_name, lead_phone, trip, clean_message],
            )
        except Exception as e:
            logger.error("Admin WA notify failed for %s: %s", admin, e)


async def notify_user_booking_confirmed(
    user_phone: str,
    user_name: str,
    booking_code: str,
    trip_title: str,
    start_date: str,
    total: str,
) -> Dict[str, Any]:
    return await send_template(
        to=user_phone,
        template_name=settings.WA_TEMPLATE_BOOKING_CONFIRMED,
        variables=[user_name, booking_code, trip_title, start_date, total],
    )


async def notify_user_payment_received(
    user_phone: str,
    user_name: str,
    amount: str,
    booking_code: str,
) -> Dict[str, Any]:
    return await send_template(
        to=user_phone,
        template_name=settings.WA_TEMPLATE_PAYMENT_RECEIVED,
        variables=[user_name, amount, booking_code],
    )


# ---------------- WEBHOOK VERIFICATION ----------------
def verify_webhook_challenge(mode: str, token: str, challenge: str) -> Optional[str]:
    """GET request Meta sends to verify your webhook URL."""
    expected = (settings.WA_VERIFY_TOKEN or "").strip()
    if not expected or mode != "subscribe" or not token:
        return None
    if hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8")):
        return challenge
    return None


def parse_webhook_event(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Extract flat events from Meta's nested webhook payload.
    Returns [{type: 'status'|'message', from, text, message_id, status, timestamp}, ...]
    """
    events: List[Dict[str, Any]] = []
    if not isinstance(payload, dict):
        return events

    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            for msg in value.get("messages") or []:
                events.append({
                    "type": "message",
                    "from": msg.get("from"),
                    "message_id": msg.get("id"),
                    "text": (msg.get("text") or {}).get("body"),
                    "timestamp": msg.get("timestamp"),
                })
            for status in value.get("statuses") or []:
                events.append({
                    "type": "status",
                    "message_id": status.get("id"),
                    "status": status.get("status"),  # sent | delivered | read | failed
                    "timestamp": status.get("timestamp"),
                })
    return events