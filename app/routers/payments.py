"""Payment endpoints — UPI QR generation, manual verification, and PayU webhook."""
import json
import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Request
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.models import Batch, Booking, Payment, Trip, User
from app.models.enums import BookingStatus, PaymentMethod, PaymentStatus
from app.schemas.schemas import (
    PaymentInitiateIn,
    PaymentOut,
    PaymentQRResponse,
    PaymentVerifyIn,
)
from app.security import get_current_user, require_admin
from app.services import booking_service, email_service, payu_service, whatsapp_service
from app.services.audit_service import record_audit

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/payments", tags=["payments"])


async def _get_travel_date_label(db: AsyncSession, batch_id: UUID) -> Optional[str]:
    batch = (await db.execute(select(Batch).where(Batch.id == batch_id))).scalar_one_or_none()
    if batch and batch.start_date:
        return batch.start_date.strftime("%d %b %Y")
    return None


async def _lookup_idempotent_response(
    db: AsyncSession,
    *,
    action: str,
    key: Optional[str],
    user_id: UUID,
) -> Optional[dict]:
    clean = (key or "").strip()
    if not clean:
        return None
    row = (
        await db.execute(
            text("""
                SELECT after_data
                FROM public.audit_log
                WHERE action = :action
                  AND user_id = :user_id
                  AND after_data->>'idempotency_key' = :key
                ORDER BY created_at DESC
                LIMIT 1
            """),
            {"action": action, "user_id": str(user_id), "key": clean},
        )
    ).mappings().first()
    if not row or not row["after_data"]:
        return None
    data = row["after_data"] if isinstance(row["after_data"], dict) else json.loads(row["after_data"])
    return data.get("response")


@router.post("/initiate", response_model=PaymentQRResponse)
async def initiate_payment(
    payload: PaymentInitiateIn,
    request: Request,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Create or reuse a Payment row (status=pending) and return a UPI QR."""
    cached = await _lookup_idempotent_response(
        db, action="payment.initiate", key=idempotency_key, user_id=user.id
    )
    if cached:
        return PaymentQRResponse(**cached)

    booking = (
        await db.execute(
            select(Booking)
            .where(Booking.id == payload.booking_id, Booking.user_id == user.id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if not booking:
        raise HTTPException(404, "Booking not found")

    booking_status = BookingStatus(booking.status)
    if booking_status not in (BookingStatus.PENDING, BookingStatus.CONFIRMED):
        raise HTTPException(400, f"Cannot pay for a {booking_status.value} booking")

    balance_due = Decimal(str(booking.balance_due or 0))
    if balance_due <= Decimal("0"):
        raise HTTPException(400, "Booking is already fully paid")

    trip = (await db.execute(select(Trip).where(Trip.id == booking.trip_id))).scalar_one()
    amount = Decimal(str(payload.amount)).quantize(Decimal("0.01"))
    if amount <= Decimal("0"):
        raise HTTPException(400, "Amount must be greater than 0")
    if payload.is_advance and trip.advance_amount is not None:
        amount = min(amount, Decimal(str(trip.advance_amount)))
    amount = min(amount, balance_due).quantize(Decimal("0.01"))

    # Reuse an open pending/processing QR payment for the same booking & advance flag
    existing = (
        await db.execute(
            select(Payment)
            .where(
                Payment.booking_id == booking.id,
                Payment.is_advance.is_(bool(payload.is_advance)),
                Payment.status.in_([PaymentStatus.PENDING, PaymentStatus.PROCESSING]),
            )
            .order_by(Payment.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    if existing and existing.gateway_order_id and existing.amount == amount:
        upi_uri = payu_service.build_upi_uri(
            amount=existing.amount,
            txn_ref=existing.gateway_order_id,
            note=f"SOS {booking.booking_code}",
            vpa=existing.upi_vpa,
        )
        qr_b64 = payu_service.generate_qr_png_base64(upi_uri)
        resp = PaymentQRResponse(
            payment_id=existing.id,
            amount=existing.amount,
            currency=existing.currency or "INR",
            upi_vpa=existing.upi_vpa or settings.UPI_VPA,
            upi_payee_name=settings.UPI_PAYEE_NAME,
            upi_uri=upi_uri,
            qr_png_base64=qr_b64,
            txn_ref=existing.gateway_order_id,
            expires_at=existing.created_at,
            status=PaymentStatus(existing.status),
        )
    else:
        qr_data = payu_service.generate_payment_qr(amount, booking.booking_code)
        payment = Payment(
            booking_id=booking.id,
            user_id=user.id,
            amount=amount,
            currency="INR",
            method=PaymentMethod.UPI_QR,
            status=PaymentStatus.PENDING,
            is_advance=payload.is_advance,
            gateway="upi_direct",
            upi_vpa=qr_data["upi_vpa"],
            gateway_order_id=qr_data["txn_ref"],
        )
        db.add(payment)
        await db.flush()
        resp = PaymentQRResponse(
            payment_id=payment.id,
            amount=amount,
            currency="INR",
            upi_vpa=qr_data["upi_vpa"],
            upi_payee_name=qr_data["upi_payee_name"],
            upi_uri=qr_data["upi_uri"],
            qr_png_base64=qr_data["qr_png_base64"],
            txn_ref=qr_data["txn_ref"],
            expires_at=qr_data["expires_at"],
            status=PaymentStatus.PENDING,
        )

    await record_audit(
        db,
        action="payment.initiate",
        user_id=user.id,
        entity="payments",
        entity_id=resp.payment_id,
        after_data={
            "booking_id": str(booking.id),
            "amount": str(resp.amount),
            "idempotency_key": (idempotency_key or "").strip() or None,
            "response": resp.model_dump(mode="json"),
        },
        request=request,
    )
    return resp


@router.post("/verify", response_model=PaymentOut)
async def verify_payment(
    payload: PaymentVerifyIn,
    background: BackgroundTasks,
    request: Request,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """User-submitted UTR after paying. Marks payment as 'processing' (idempotent)."""
    cached = await _lookup_idempotent_response(
        db, action="payment.verify", key=idempotency_key, user_id=user.id
    )
    if cached:
        return PaymentOut(**cached)

    payment = (
        await db.execute(
            select(Payment)
            .where(Payment.id == payload.payment_id, Payment.user_id == user.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if not payment:
        raise HTTPException(404, "Payment not found")

    txn_ref = (payload.upi_txn_ref or "").strip()
    if not txn_ref:
        raise HTTPException(400, "UPI transaction reference (UTR) is required")

    pay_status = PaymentStatus(payment.status)
    if pay_status == PaymentStatus.PROCESSING and payment.upi_txn_ref == txn_ref:
        return payment
    if pay_status != PaymentStatus.PENDING:
        raise HTTPException(400, f"Payment is already {pay_status.value}")

    before_status = pay_status.value
    payment.upi_txn_ref = txn_ref
    payment.upi_screenshot_url = payload.upi_screenshot_url
    payment.status = PaymentStatus.PROCESSING
    await db.flush()

    booking = (await db.execute(select(Booking).where(Booking.id == payment.booking_id))).scalar_one()
    booking_status_val = BookingStatus(booking.status).value

    out = PaymentOut.model_validate(payment)
    await record_audit(
        db,
        action="payment.verify",
        user_id=user.id,
        entity="payments",
        entity_id=payment.id,
        before_data={"status": before_status},
        after_data={
            "status": PaymentStatus.PROCESSING.value,
            "upi_txn_ref": txn_ref,
            "idempotency_key": (idempotency_key or "").strip() or None,
            "response": out.model_dump(mode="json"),
        },
        request=request,
    )

    background.add_task(
        _notify_admin_payment_pending,
        booking.booking_code,
        user.full_name,
        payment.amount,
        txn_ref,
        booking_status_val,
    )
    return payment


@router.post("/admin/{payment_id}/approve", response_model=PaymentOut)
async def admin_approve_payment(
    payment_id: UUID,
    background: BackgroundTasks,
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Admin confirms UPI payment landed. Confirms booking + writes audit trail."""
    payment = (
        await db.execute(
            select(Payment)
            .where(Payment.id == payment_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if not payment:
        raise HTTPException(404, "Payment not found")

    pay_status = PaymentStatus(payment.status)
    if pay_status == PaymentStatus.SUCCESS:
        raise HTTPException(400, "Already approved")
    if pay_status not in (PaymentStatus.PENDING, PaymentStatus.PROCESSING):
        raise HTTPException(400, f"Cannot approve a payment in '{pay_status.value}' state")

    booking = (await db.execute(select(Booking).where(Booking.id == payment.booking_id))).scalar_one()
    before_booking_status = BookingStatus(booking.status).value
    was_pending = before_booking_status == BookingStatus.PENDING.value

    booking = await booking_service.confirm_booking(db, booking, payment.amount)
    now = datetime.now(timezone.utc)
    payment.status = PaymentStatus.SUCCESS
    payment.manually_verified_by = admin.id
    payment.manually_verified_at = now
    payment.completed_at = now
    await db.flush()

    await record_audit(
        db,
        action="payment.approve",
        user_id=admin.id,
        entity="payments",
        entity_id=payment.id,
        before_data={"payment_status": pay_status.value, "booking_status": before_booking_status},
        after_data={
            "payment_status": PaymentStatus.SUCCESS.value,
            "booking_status": BookingStatus(booking.status).value,
            "upi_txn_ref": payment.upi_txn_ref,
            "amount": str(payment.amount),
        },
        request=request,
    )

    if BookingStatus(booking.status) == BookingStatus.CONFIRMED:
        customer = (await db.execute(select(User).where(User.id == booking.user_id))).scalar_one()
        trip = (await db.execute(select(Trip).where(Trip.id == booking.trip_id))).scalar_one()
        travel_date_label = await _get_travel_date_label(db, booking.batch_id)
        background.add_task(
            _notify_user_booking_confirmed_bg,
            customer.phone,
            customer.email,
            customer.full_name,
            booking.booking_code,
            trip.title,
            str(booking.total_amount),
            travel_date_label,
            str(booking.advance_paid),
            str(booking.balance_due),
            was_pending,
        )
    return payment


@router.post("/admin/{payment_id}/reject", response_model=PaymentOut)
async def admin_reject_payment(
    payment_id: UUID,
    request: Request,
    reason: str = Query(default="", max_length=500),
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    payment = (
        await db.execute(
            select(Payment)
            .where(Payment.id == payment_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if not payment:
        raise HTTPException(404, "Payment not found")

    pay_status = PaymentStatus(payment.status)
    if pay_status == PaymentStatus.SUCCESS:
        raise HTTPException(400, "Cannot reject an already approved payment")
    if pay_status == PaymentStatus.FAILED:
        raise HTTPException(400, "Payment is already rejected")

    clean_reason = (reason or "").strip() or "Payment could not be verified"
    payment.status = PaymentStatus.FAILED
    payment.failure_reason = clean_reason
    await db.flush()

    await record_audit(
        db,
        action="payment.reject",
        user_id=admin.id,
        entity="payments",
        entity_id=payment.id,
        before_data={"payment_status": pay_status.value},
        after_data={"payment_status": PaymentStatus.FAILED.value, "reason": clean_reason},
        request=request,
    )
    return payment


@router.post("/webhook/payu", include_in_schema=False)
async def payu_webhook(
    request: Request,
    background: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    body = await request.body()
    signature = request.headers.get("X-PayU-Signature", "")
    if not payu_service.verify_payu_webhook_signature(body, signature):
        raise HTTPException(401, "Invalid signature")

    data = await request.json()
    txn_ref = data.get("txnid")
    status_str = (data.get("status") or "").lower()
    if not txn_ref:
        return {"ok": True}

    payment = (
        await db.execute(
            select(Payment)
            .where(Payment.gateway_order_id == txn_ref)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if not payment:
        return {"ok": True}
    if PaymentStatus(payment.status) == PaymentStatus.SUCCESS:
        return {"ok": True}

    before_status = PaymentStatus(payment.status).value
    payment.gateway_response = data
    if status_str == "success":
        booking = (
            await db.execute(select(Booking).where(Booking.id == payment.booking_id))
        ).scalar_one_or_none()
        if not booking:
            logger.error("Booking %s missing for PayU payment %s", payment.booking_id, payment.id)
            return {"ok": True}
        was_pending = BookingStatus(booking.status) == BookingStatus.PENDING
        booking = await booking_service.confirm_booking(db, booking, payment.amount)
        payment.status = PaymentStatus.SUCCESS
        payment.completed_at = datetime.now(timezone.utc)
        await db.flush()
        await record_audit(
            db,
            action="payment.webhook_success",
            user_id=payment.user_id,
            entity="payments",
            entity_id=payment.id,
            before_data={"status": before_status},
            after_data={"status": PaymentStatus.SUCCESS.value, "txn_ref": txn_ref},
            request=request,
        )
        if BookingStatus(booking.status) == BookingStatus.CONFIRMED:
            customer = (await db.execute(select(User).where(User.id == booking.user_id))).scalar_one()
            trip = (await db.execute(select(Trip).where(Trip.id == booking.trip_id))).scalar_one()
            travel_date_label = await _get_travel_date_label(db, booking.batch_id)
            background.add_task(
                _notify_user_booking_confirmed_bg,
                customer.phone,
                customer.email,
                customer.full_name,
                booking.booking_code,
                trip.title,
                str(booking.total_amount),
                travel_date_label,
                str(booking.advance_paid),
                str(booking.balance_due),
                was_pending,
            )
    else:
        payment.status = PaymentStatus.FAILED
        payment.failure_reason = status_str or "failed"
        await db.flush()
        await record_audit(
            db,
            action="payment.webhook_failed",
            user_id=payment.user_id,
            entity="payments",
            entity_id=payment.id,
            before_data={"status": before_status},
            after_data={"status": PaymentStatus.FAILED.value, "reason": payment.failure_reason},
            request=request,
        )
    return {"ok": True}


async def _notify_admin_payment_pending(
    booking_code: str,
    name: str,
    amount: Decimal,
    txn_ref: str,
    booking_status: str = "pending",
):
    extra = f"\nNOTE: booking status is '{booking_status}'" if booking_status not in ("pending", "confirmed") else ""
    for admin_wa in settings.admin_wa_numbers:
        try:
            await whatsapp_service.send_text(
                admin_wa,
                f"New UPI payment pending verification\n"
                f"Booking: {booking_code}\nCustomer: {name}\n"
                f"Amount: ₹{amount}\nUTR: {txn_ref}{extra}",
            )
        except Exception:
            logger.exception("Admin WhatsApp alert failed for %s", booking_code)


async def _notify_user_booking_confirmed_bg(
    phone: Optional[str],
    email: Optional[str],
    name: str,
    booking_code: str,
    trip_title: str,
    total: str,
    travel_date: Optional[str] = None,
    amount_paid: Optional[str] = None,
    balance_due: Optional[str] = None,
    send_admin_alert: bool = False,
):
    try:
        if phone:
            await whatsapp_service.notify_user_booking_confirmed(
                phone,
                name,
                booking_code,
                trip_title,
                travel_date or "TBD",
                amount_paid if amount_paid is not None else total,
            )
    except Exception:
        logger.exception("WhatsApp confirmation failed for %s", booking_code)
    try:
        if email:
            await email_service.send_booking_confirmation_email(
                email=email,
                name=name,
                booking_code=booking_code,
                trip_title=trip_title,
                total=total,
                travel_date=travel_date,
                amount_paid=amount_paid,
                balance_due=balance_due,
            )
    except Exception:
        logger.exception("Email confirmation failed for %s", booking_code)
    if send_admin_alert:
        try:
            await email_service.send_admin_booking_alert(
                booking_code=booking_code,
                trip_title=trip_title,
                customer_name=name,
                total=amount_paid if amount_paid is not None else total,
            )
        except Exception:
            logger.exception("Admin email alert failed for %s", booking_code)