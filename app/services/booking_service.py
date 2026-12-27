"""
Core booking engine — the heart of the app.
Uses the DB's reserve_seats() / confirm_seats() / release_seats() functions
plus row-level FOR UPDATE locks in a fixed order: Booking -> Batch -> Coupon.
"""
import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Batch, Booking, Coupon, Traveller, Trip, User
from app.models.enums import BatchStatus, BookingStatus, LeadSource
from app.schemas.schemas import BookingCreate

logger = logging.getLogger(__name__)

_TWO_DP = Decimal("0.01")
_SMALLINT_MAX = 32767


def _to_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _validate_seats(seats: int) -> None:
    if seats <= 0 or seats > _SMALLINT_MAX:
        raise HTTPException(400, "Invalid seat count")


def _enum_val(value) -> str:
    return (value.value if hasattr(value, "value") else str(value)).lower()


def _compute_batch_status(total_seats: int, booked_seats: int, reserved_seats: int) -> BatchStatus:
    avail = total_seats - booked_seats - reserved_seats
    if avail <= 0:
        return BatchStatus.SOLD_OUT
    if avail <= 3:
        return BatchStatus.FEW_SEATS_LEFT
    if avail <= total_seats * 0.3:
        return BatchStatus.FILLING_FAST
    return BatchStatus.OPEN


async def _recompute_batch_status(db: AsyncSession, batch_id: UUID) -> None:
    batch = (
        await db.execute(
            select(Batch)
            .where(Batch.id == batch_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if not batch:
        return
    if _enum_val(batch.status) in (BatchStatus.CANCELLED.value, BatchStatus.COMPLETED.value):
        return
    batch.status = _compute_batch_status(batch.total_seats, batch.booked_seats, batch.reserved_seats)


async def _reserve_seats_atomic(db: AsyncSession, batch_id: UUID, seats: int) -> bool:
    """Call Postgres reserve_seats(uuid, smallint) which does SELECT ... FOR UPDATE."""
    _validate_seats(seats)
    result = await db.execute(
        text("SELECT reserve_seats(CAST(:bid AS uuid), CAST(:seats AS smallint))"),
        {"bid": str(batch_id), "seats": seats},
    )
    return bool(result.scalar())


async def _release_seats_atomic(db: AsyncSession, batch_id: UUID, seats: int) -> None:
    _validate_seats(seats)
    await db.execute(
        text("SELECT release_seats(CAST(:bid AS uuid), CAST(:seats AS smallint))"),
        {"bid": str(batch_id), "seats": seats},
    )


async def _confirm_seats_atomic(db: AsyncSession, batch_id: UUID, seats: int) -> None:
    _validate_seats(seats)
    await db.execute(
        text("SELECT confirm_seats(CAST(:bid AS uuid), CAST(:seats AS smallint))"),
        {"bid": str(batch_id), "seats": seats},
    )


async def _apply_coupon(
    db: AsyncSession, coupon_code: str, base_amount: Decimal, user_id: UUID
) -> tuple[Optional[Coupon], Decimal]:
    """Returns (coupon, discount_amount). Locks coupon row to prevent overuse races."""
    code = coupon_code.strip().upper()
    coupon = (
        await db.execute(
            select(Coupon)
            .where(Coupon.code == code, Coupon.is_active.is_(True))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if not coupon:
        raise HTTPException(400, f"Coupon '{coupon_code.strip()}' is invalid")

    now = datetime.now(timezone.utc)
    if coupon.valid_from is not None and now < _to_utc(coupon.valid_from):
        raise HTTPException(400, "Coupon not yet active")
    if coupon.valid_until is not None and now > _to_utc(coupon.valid_until):
        raise HTTPException(400, "Coupon has expired")
    if coupon.min_order_value is not None and base_amount < Decimal(str(coupon.min_order_value)):
        raise HTTPException(400, f"Minimum order ₹{coupon.min_order_value} required for this coupon")
    if coupon.usage_limit is not None and coupon.used_count >= coupon.usage_limit:
        raise HTTPException(400, "Coupon usage limit reached")

    discount_type = _enum_val(coupon.discount_type)
    if discount_type == "percent":
        discount = (
            base_amount * Decimal(str(coupon.discount_value)) / Decimal("100")
        ).quantize(_TWO_DP)
        if coupon.max_discount is not None:
            discount = min(discount, Decimal(str(coupon.max_discount)).quantize(_TWO_DP))
    else:
        discount = Decimal(str(coupon.discount_value)).quantize(_TWO_DP)

    discount = max(Decimal("0.00"), min(discount, base_amount))
    return coupon, discount


async def _release_coupon_if_used(db: AsyncSession, coupon_id: Optional[UUID]) -> None:
    """Decrement coupon.used_count when an unpaid PENDING booking is cancelled/expired."""
    if not coupon_id:
        return
    coupon = (
        await db.execute(
            select(Coupon)
            .where(Coupon.id == coupon_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if coupon and coupon.used_count > 0:
        coupon.used_count -= 1


async def create_booking(
    db: AsyncSession,
    user: User,
    payload: BookingCreate,
    client_ip: Optional[str] = None,
    source: LeadSource = LeadSource.WEBSITE_FORM,
) -> Booking:
    """
    Atomic booking creation:
    1. Validate batch (exists, open status, not in the past) + trip existence
    2. Lock batch row & reserve seats (SELECT FOR UPDATE inside DB function)
    3. Lock & apply coupon (if any), price out base + discount + GST
    4. Create booking + travellers (payment is a separate step)
    """
    seats = len(payload.travellers)
    _validate_seats(seats)

    batch = (
        await db.execute(select(Batch).where(Batch.id == payload.batch_id))
    ).scalar_one_or_none()
    if not batch:
        raise HTTPException(404, "Batch not found")

    batch_status = _enum_val(batch.status)
    if batch_status in (BatchStatus.CANCELLED.value, BatchStatus.COMPLETED.value):
        raise HTTPException(400, f"Cannot book a {batch_status} batch")
    if batch.start_date < datetime.now(timezone.utc).date():
        raise HTTPException(400, "Cannot book a past batch")

    trip = (
        await db.execute(select(Trip).where(Trip.id == batch.trip_id))
    ).scalar_one_or_none()
    if not trip:
        raise HTTPException(404, "Trip not found")

    # Lock order: Batch -> Coupon
    reserved = await _reserve_seats_atomic(db, batch.id, seats)
    if not reserved:
        raise HTTPException(409, "Not enough seats available in this batch")

    unit_price = Decimal(
        str(batch.price_override if batch.price_override is not None else trip.base_price)
    )
    base_amount = (unit_price * seats).quantize(_TWO_DP)

    discount_amount = Decimal("0.00")
    coupon_id = None
    if payload.coupon_code and payload.coupon_code.strip():
        coupon, discount_amount = await _apply_coupon(db, payload.coupon_code, base_amount, user.id)
        coupon_id = coupon.id
        coupon.used_count += 1

    taxable = max(base_amount - discount_amount, Decimal("0.00"))
    gst_pct = Decimal(str(trip.gst_pct if trip.gst_pct is not None else 0))
    gst_amount = (taxable * gst_pct / Decimal("100")).quantize(_TWO_DP)
    total_amount = (taxable + gst_amount).quantize(_TWO_DP)

    booking = Booking(
        user_id=user.id,
        trip_id=trip.id,
        batch_id=batch.id,
        travellers_count=seats,
        base_amount=base_amount,
        discount_amount=discount_amount,
        gst_amount=gst_amount,
        total_amount=total_amount,
        advance_paid=Decimal("0.00"),
        balance_due=total_amount,
        status=BookingStatus.PENDING,
        coupon_id=coupon_id,
        special_requests=payload.special_requests,
        pickup_point=payload.pickup_point,
        booked_from_ip=client_ip,
        booked_from_source=source,
    )
    db.add(booking)
    await db.flush()  # get booking.id

    # Guarantee exactly one lead traveller (first explicit is_lead, else index 0)
    lead_idx = next((i for i, tv in enumerate(payload.travellers) if tv.is_lead), 0)
    for i, tv in enumerate(payload.travellers):
        db.add(
            Traveller(
                booking_id=booking.id,
                is_lead=(i == lead_idx),
                full_name=tv.full_name,
                age=tv.age,
                gender=tv.gender,
                phone=tv.phone,
                email=tv.email,
                id_proof_type=tv.id_proof_type,
                id_proof_number=tv.id_proof_number,
                medical_conditions=tv.medical_conditions,
                blood_group=tv.blood_group,
                emergency_contact_name=tv.emergency_contact_name,
                emergency_contact_phone=tv.emergency_contact_phone,
            )
        )
    await db.flush()
    return booking


async def confirm_booking(db: AsyncSession, booking: Booking, paid_amount: Decimal) -> Booking:
    """Locks booking row, records payment, and moves reserved -> booked once advance is covered."""
    paid = Decimal(str(paid_amount)).quantize(_TWO_DP)
    if paid <= Decimal("0.00"):
        raise HTTPException(400, "Payment amount must be greater than 0")

    locked = (
        await db.execute(
            select(Booking)
            .where(Booking.id == booking.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if not locked:
        raise HTTPException(404, "Booking not found")

    current = BookingStatus(locked.status)
    if current == BookingStatus.CANCELLED:
        raise HTTPException(409, "Cannot confirm a cancelled booking")

    locked.advance_paid = (Decimal(str(locked.advance_paid or 0)) + paid).quantize(_TWO_DP)
    locked.balance_due = max(
        Decimal(str(locked.total_amount)) - locked.advance_paid, Decimal("0.00")
    ).quantize(_TWO_DP)

    trip = (
        await db.execute(select(Trip).where(Trip.id == locked.trip_id))
    ).scalar_one_or_none()
    if not trip:
        raise HTTPException(404, "Trip not found")

    # Cap required advance at total_amount so a discounted booking paid in full still confirms
    configured_advance = Decimal(
        str(trip.advance_amount if trip.advance_amount is not None else 0)
    )
    required_advance = min(configured_advance, Decimal(str(locked.total_amount)))

    if current == BookingStatus.PENDING and locked.advance_paid >= required_advance:
        await _confirm_seats_atomic(db, locked.batch_id, locked.travellers_count)
        locked.status = BookingStatus.CONFIRMED
        locked.confirmed_at = datetime.now(timezone.utc)

    await db.flush()
    return locked


async def cancel_booking(db: AsyncSession, booking: Booking, reason: str = "") -> Booking:
    """Locks booking (and batch/coupon as needed), releases seats once, refreshes batch status."""
    locked = (
        await db.execute(
            select(Booking)
            .where(Booking.id == booking.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if not locked:
        raise HTTPException(404, "Booking not found")

    current = BookingStatus(locked.status)
    if current == BookingStatus.CANCELLED:
        raise HTTPException(400, "Booking already cancelled")

    if current == BookingStatus.PENDING:
        await _release_seats_atomic(db, locked.batch_id, locked.travellers_count)
        await _recompute_batch_status(db, locked.batch_id)
        await _release_coupon_if_used(db, locked.coupon_id)
    elif current == BookingStatus.CONFIRMED:
        batch = (
            await db.execute(
                select(Batch)
                .where(Batch.id == locked.batch_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if batch:
            batch.booked_seats = max(batch.booked_seats - locked.travellers_count, 0)
            if _enum_val(batch.status) not in (
                BatchStatus.CANCELLED.value,
                BatchStatus.COMPLETED.value,
            ):
                batch.status = _compute_batch_status(
                    batch.total_seats, batch.booked_seats, batch.reserved_seats
                )
    else:
        raise HTTPException(409, f"Cannot cancel a booking in '{current.value}' state")

    locked.status = BookingStatus.CANCELLED
    locked.cancelled_at = datetime.now(timezone.utc)
    locked.cancellation_reason = (reason or "").strip()
    await db.flush()
    return locked