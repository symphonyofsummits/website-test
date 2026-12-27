"""Transactional HTML email service (Brevo, Resend, Gmail SMTP, generic SMTP, or dev-log)."""
import asyncio
import json
import logging
import smtplib
import urllib.error
import urllib.request
from decimal import Decimal, InvalidOperation
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
from html import escape
from typing import Any, Optional

from app.config import settings

logger = logging.getLogger(__name__)


def _clean_header(value: str) -> str:
    return " ".join(str(value or "").splitlines()).strip()


def _brand_name() -> str:
    return _clean_header(settings.EMAIL_FROM_NAME or "Symphony of Summits")


def _site_url() -> str:
    return (settings.APP_BASE_URL or "https://symphonyofsummits.com").rstrip("/")


def _fmt_inr(value: Any) -> str:
    if value is None:
        return "₹0.00"
    try:
        return f"₹{Decimal(str(value)):,.2f}"
    except (InvalidOperation, ValueError):
        return escape(str(value))


def _layout(title: str, body_html: str) -> str:
    safe_brand = escape(_brand_name())
    safe_title = escape(title)
    safe_url = escape(_site_url(), quote=True)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{safe_title}</title>
</head>
<body style="margin:0;padding:0;background:#f1f5f9;font-family:Arial,Helvetica,sans-serif;color:#0f172a;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="padding:24px 12px;">
    <tr>
      <td align="center">
        <table role="presentation" width="600" cellspacing="0" cellpadding="0"
               style="max-width:600px;width:100%;background:#ffffff;border-radius:10px;overflow:hidden;border:1px solid #e2e8f0;">
          <tr>
            <td style="background:#0f172a;padding:24px 28px;color:#ffffff;">
              <div style="font-size:12px;letter-spacing:1.4px;text-transform:uppercase;color:#94a3b8;">{safe_brand}</div>
              <h1 style="margin:8px 0 0;font-size:22px;font-weight:700;color:#ffffff;">{safe_title}</h1>
            </td>
          </tr>
          <tr>
            <td style="padding:28px;font-size:15px;line-height:1.6;color:#1e293b;">
              {body_html}
            </td>
          </tr>
          <tr>
            <td style="padding:18px 28px;background:#f8fafc;border-top:1px solid #e2e8f0;font-size:12px;color:#64748b;">
              Need help? Reply to this email or visit
              <a href="{safe_url}" style="color:#0f766e;text-decoration:none;">{safe_url}</a>.
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>"""


def _detail_rows(rows: list[tuple[str, str]]) -> str:
    trs = "".join(
        f'<tr><td style="padding:8px 0;color:#64748b;font-size:14px;border-bottom:1px solid #f1f5f9;">{escape(label)}</td>'
        f'<td style="padding:8px 0;color:#0f172a;font-size:14px;font-weight:600;text-align:right;border-bottom:1px solid #f1f5f9;">{val}</td></tr>'
        for label, val in rows
    )
    return f'<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="margin:16px 0;">{trs}</table>'


def _send_via_resend(
    api_key: str,
    from_name: str,
    from_email: str,
    to_email: str,
    subject: str,
    html_body: str,
    text_body: str,
) -> None:
    payload = json.dumps({
        "from": formataddr((from_name, from_email)),
        "to": [to_email],
        "subject": subject,
        "html": html_body,
        "text": text_body,
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://api.resend.com/emails",
        data=payload,
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "SymphonyOfSummits/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        if resp.status >= 400:
            raise RuntimeError(f"Resend returned HTTP {resp.status}")


def _send_via_brevo(
    api_key: str,
    from_name: str,
    from_email: str,
    to_email: str,
    subject: str,
    html_body: str,
    text_body: str,
) -> None:
    payload = json.dumps({
        "sender": {"name": from_name, "email": from_email},
        "to": [{"email": to_email}],
        "subject": subject,
        "htmlContent": html_body,
        "textContent": text_body,
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://api.brevo.com/v3/smtp/email",
        data=payload,
        method="POST",
        headers={
            "api-key": api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "SymphonyOfSummits/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        if resp.status >= 400:
            raise RuntimeError(f"Brevo returned HTTP {resp.status}")


def _send_via_smtp(
    host: str,
    port: int,
    user: Optional[str],
    password: Optional[str],
    from_name: str,
    from_email: str,
    to_email: str,
    subject: str,
    html_body: str,
    text_body: str,
    reply_to: Optional[str] = None,
) -> None:
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = formataddr((from_name, from_email))
    msg["To"] = to_email
    if reply_to and reply_to.lower() != from_email.lower():
        msg["Reply-To"] = reply_to
    msg.attach(MIMEText(text_body, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=15) as server:
            if user and password:
                server.login(user, password)
            server.sendmail(from_email, [to_email], msg.as_string())
    else:
        with smtplib.SMTP(host, port, timeout=15) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            if user and password:
                server.login(user, password)
            server.sendmail(from_email, [to_email], msg.as_string())


def _resolve_provider() -> Optional[str]:
    available = {
        "resend": bool((settings.RESEND_API_KEY or "").strip()),
        "brevo": bool((settings.BREVO_API_KEY or "").strip()),
        "gmail": bool((settings.GMAIL_USER or "").strip() and (settings.GMAIL_APP_PASSWORD or "").strip()),
        "smtp": bool((settings.SMTP_HOST or "").strip()),
    }
    preferred = (settings.EMAIL_PROVIDER or "").strip().lower()
    if preferred in available and available[preferred]:
        return preferred
    for name in ("resend", "brevo", "gmail", "smtp"):
        if available[name]:
            return name
    return None


async def send_email(
    to_email: str,
    subject: str,
    html_body: str,
    text_body: Optional[str] = None,
) -> bool:
    if not to_email:
        return False

    clean_subject = _clean_header(subject)
    from_name = _brand_name()
    from_email = _clean_header(settings.EMAIL_FROM or "no-reply@symphonyofsummits.com")
    plain = text_body or clean_subject
    provider = _resolve_provider()

    try:
        if provider == "resend":
            await asyncio.to_thread(
                _send_via_resend,
                settings.RESEND_API_KEY.strip(),
                from_name,
                from_email,
                to_email,
                clean_subject,
                html_body,
                plain,
            )
        elif provider == "brevo":
            await asyncio.to_thread(
                _send_via_brevo,
                settings.BREVO_API_KEY.strip(),
                from_name,
                from_email,
                to_email,
                clean_subject,
                html_body,
                plain,
            )
        elif provider == "gmail":
            gmail_addr = settings.GMAIL_USER.strip()
            await asyncio.to_thread(
                _send_via_smtp,
                "smtp.gmail.com",
                465,
                gmail_addr,
                settings.GMAIL_APP_PASSWORD.strip(),
                from_name,
                gmail_addr,
                to_email,
                clean_subject,
                html_body,
                plain,
                from_email,
            )
        elif provider == "smtp":
            await asyncio.to_thread(
                _send_via_smtp,
                settings.SMTP_HOST.strip(),
                int(settings.SMTP_PORT or 587),
                (settings.SMTP_USER or "").strip() or None,
                (settings.SMTP_PASSWORD or "").strip() or None,
                from_name,
                from_email,
                to_email,
                clean_subject,
                html_body,
                plain,
                None,
            )
        else:
            logger.warning(
                "Email skipped (no email provider configured) | to=%s | subject=%s",
                to_email,
                clean_subject,
            )
            return False

        logger.info("Email sent via %s to %s (%s)", provider, to_email, clean_subject)
        return True
    except (urllib.error.URLError, smtplib.SMTPException, OSError, RuntimeError) as exc:
        logger.error("Email failed via %s to %s (%s): %s", provider, to_email, clean_subject, exc)
        return False


async def send_booking_confirmation_email(
    email: str,
    name: str,
    booking_code: str,
    trip_title: str,
    total: Any,
    travel_date: Optional[str] = None,
    amount_paid: Optional[Any] = None,
    balance_due: Optional[Any] = None,
) -> bool:
    rows = [
        ("Booking Code", escape(str(booking_code))),
        ("Trip", escape(str(trip_title))),
    ]
    if travel_date:
        rows.append(("Departure Date", escape(str(travel_date))))

    has_partial = False
    if balance_due is not None:
        try:
            has_partial = Decimal(str(balance_due)) > Decimal("0")
        except (InvalidOperation, ValueError):
            has_partial = False

    if amount_paid is not None and has_partial:
        rows.append(("Total Amount", _fmt_inr(total)))
        rows.append(("Amount Paid", _fmt_inr(amount_paid)))
        rows.append(("Balance Due", _fmt_inr(balance_due)))
    else:
        rows.append(("Total Paid", _fmt_inr(amount_paid if amount_paid is not None else total)))

    body = (
        f"<p style='margin:0 0 14px;'>Hi {escape(name or 'Trekker')},</p>"
        f"<p style='margin:0 0 14px;'>Your booking for <strong>{escape(trip_title)}</strong> is confirmed. "
        f"Here are your booking details:</p>"
        f"{_detail_rows(rows)}"
        f"<p style='margin:16px 0 0;color:#475569;font-size:14px;'>Our team will share the packing checklist and "
        f"pickup coordination details ahead of departure.</p>"
    )
    subject = f"Booking Confirmed: {booking_code} — {trip_title}"
    plain_parts = [f"Hi {name or 'Trekker'}, your booking {booking_code} for {trip_title} is confirmed."]
    if travel_date:
        plain_parts.append(f"Departure: {travel_date}.")
    plain_parts.append(
        f"Paid: {_fmt_inr(amount_paid if amount_paid is not None else total)}"
        + (f" | Balance due: {_fmt_inr(balance_due)}." if has_partial else ".")
    )
    return await send_email(email, subject, _layout("Booking Confirmed", body), " ".join(plain_parts))


async def send_booking_cancellation_email(
    email: str,
    name: str,
    booking_code: str,
    trip_title: str,
    reason: Optional[str] = None,
    refund_amount: Optional[Any] = None,
) -> bool:
    rows = [
        ("Booking Code", escape(str(booking_code))),
        ("Trip", escape(str(trip_title))),
    ]
    if refund_amount is not None:
        rows.append(("Refund Amount", _fmt_inr(refund_amount)))
    if reason:
        rows.append(("Reason", escape(str(reason))))

    body = (
        f"<p style='margin:0 0 14px;'>Hi {escape(name or 'Trekker')},</p>"
        f"<p style='margin:0 0 14px;'>Your booking has been cancelled and your seats have been released.</p>"
        f"{_detail_rows(rows)}"
    )
    subject = f"Booking Cancelled: {booking_code}"
    plain = f"Hi {name or 'Trekker'}, your booking {booking_code} for {trip_title} has been cancelled."
    return await send_email(email, subject, _layout("Booking Cancelled", body), plain)


async def send_gear_rental_confirmation_email(
    email: str,
    name: str,
    rental_code: str,
    start_date: str,
    end_date: str,
    total_rent: Any,
    total_deposit: Any,
) -> bool:
    rows = [
        ("Rental Code", escape(str(rental_code))),
        ("Pickup Date", escape(str(start_date))),
        ("Return Date", escape(str(end_date))),
        ("Total Rent", _fmt_inr(total_rent)),
        ("Refundable Deposit", _fmt_inr(total_deposit)),
    ]
    body = (
        f"<p style='margin:0 0 14px;'>Hi {escape(name or 'Trekker')},</p>"
        f"<p style='margin:0 0 14px;'>Your trekking gear reservation is confirmed.</p>"
        f"{_detail_rows(rows)}"
    )
    subject = f"Gear Rental Reserved: {rental_code}"
    plain = (
        f"Hi {name or 'Trekker'}, gear rental {rental_code} ({start_date} to {end_date}) is reserved. "
        f"Rent: {_fmt_inr(total_rent)} | Deposit: {_fmt_inr(total_deposit)}."
    )
    return await send_email(email, subject, _layout("Gear Rental Confirmed", body), plain)


async def send_admin_booking_alert(
    booking_code: str,
    trip_title: str,
    customer_name: str,
    total: Any,
) -> bool:
    admin_email = (settings.ADMIN_EMAIL or "").strip()
    if not admin_email:
        return False
    rows = [
        ("Booking Code", escape(str(booking_code))),
        ("Trip", escape(str(trip_title))),
        ("Customer", escape(str(customer_name))),
        ("Amount", _fmt_inr(total)),
    ]
    body = f"<p style='margin:0 0 14px;'>A booking has been confirmed:</p>{_detail_rows(rows)}"
    plain = f"New confirmed booking {booking_code} for {trip_title} by {customer_name} ({_fmt_inr(total)})."
    return await send_email(
        admin_email,
        f"New Confirmed Booking: {booking_code}",
        _layout("Admin Booking Alert", body),
        plain,
    )


async def send_lead_acknowledgement_email(
    email: str,
    name: str,
    trip_title: str = "General Enquiry",
) -> bool:
    topic = (trip_title or "General Enquiry").strip() or "General Enquiry"
    rows = [("Enquiry Topic", escape(topic))]
    body = (
        f"<p style='margin:0 0 14px;'>Hi {escape(name or 'Traveller')},</p>"
        f"<p style='margin:0 0 14px;'>Thanks for reaching out to {escape(_brand_name())}. "
        f"We've received your enquiry and our team will share details shortly.</p>"
        f"{_detail_rows(rows)}"
    )
    subject = f"We received your enquiry — {topic}"
    plain = (
        f"Hi {name or 'Traveller'}, we've received your enquiry regarding {topic}. "
        f"Our team will get back to you shortly."
    )
    return await send_email(email, subject, _layout("Enquiry Received", body), plain)