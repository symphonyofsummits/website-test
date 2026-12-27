"""Booking endpoints."""
from datetime import date
from decimal import Decimal
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.models import Batch, Booking, Payment, Trip, User
from app.models.enums import LeadSource
from app.schemas.schemas import BookingCreate, BookingOut
from app.security import get_current_user
from app.services import booking_service

router = APIRouter(prefix="/bookings", tags=["bookings"])


class BookingSummaryOut(BookingOut):
    trip_title: Optional[str] = None
    trip_slug: Optional[str] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    advance_amount: Optional[Decimal] = None
    latest_payment_status: Optional[str] = None
    latest_payment_utr: Optional[str] = None
    latest_payment_amount: Optional[Decimal] = None


def _enum_val(v) -> Optional[str]:
    if v is None:
        return None
    return v.value if hasattr(v, "value") else str(v)


async def _fetch_booking_with_travellers(
    db: AsyncSession, booking_id: UUID, user_id: UUID
) -> Booking:
    stmt = (
        select(Booking)
        .options(selectinload(Booking.travellers))
        .where(Booking.id == booking_id, Booking.user_id == user_id)
        .execution_options(populate_existing=True)
    )
    return (await db.execute(stmt)).scalar_one()


@router.post("", response_model=BookingOut, status_code=201)
async def create_booking(
    payload: BookingCreate,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    client_ip = request.client.host if request.client else None
    booking = await booking_service.create_booking(
        db=db,
        user=user,
        payload=payload,
        client_ip=client_ip,
        source=LeadSource.WEBSITE_FORM,
    )
    return await _fetch_booking_with_travellers(db, booking.id, user.id)


@router.get("", response_model=List[BookingSummaryOut])
async def my_bookings(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(Booking)
        .options(selectinload(Booking.travellers))
        .where(Booking.user_id == user.id)
        .order_by(Booking.created_at.desc())
    )
    bookings = (await db.execute(stmt)).scalars().all()
    if not bookings:
        return []

    booking_ids = [b.id for b in bookings]
    trip_ids = {b.trip_id for b in bookings if b.trip_id}
    batch_ids = {b.batch_id for b in bookings if b.batch_id}

    trips_map = (
        {
            t.id: t
            for t in (
                await db.execute(select(Trip).where(Trip.id.in_(trip_ids)))
            ).scalars().all()
        }
        if trip_ids
        else {}
    )
    batches_map = (
        {
            bt.id: bt
            for bt in (
                await db.execute(select(Batch).where(Batch.id.in_(batch_ids)))
            ).scalars().all()
        }
        if batch_ids
        else {}
    )

    latest_pay = {}
    pay_rows = (
        await db.execute(
            select(Payment)
            .where(Payment.booking_id.in_(booking_ids))
            .order_by(Payment.created_at.desc())
        )
    ).scalars().all()
    for p in pay_rows:
        if p.booking_id not in latest_pay:
            latest_pay[p.booking_id] = p

    out: List[BookingSummaryOut] = []
    for b in bookings:
        base = BookingOut.model_validate(b).model_dump()
        t = trips_map.get(b.trip_id)
        bt = batches_map.get(b.batch_id)
        lp = latest_pay.get(b.id)
        out.append(
            BookingSummaryOut(
                **base,
                trip_title=t.title if t else None,
                trip_slug=t.slug if t else None,
                start_date=bt.start_date if bt else None,
                end_date=bt.end_date if bt else None,
                advance_amount=t.advance_amount if t else None,
                latest_payment_status=_enum_val(lp.status) if lp else None,
                latest_payment_utr=(
                    getattr(lp, "upi_txn_ref", None) or getattr(lp, "txn_ref", None)
                    if lp
                    else None
                ),
                latest_payment_amount=lp.amount if lp else None,
            )
        )
    return out


@router.get("/{booking_id}", response_model=BookingOut)
async def booking_detail(
    booking_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(Booking)
        .options(selectinload(Booking.travellers))
        .where(Booking.id == booking_id, Booking.user_id == user.id)
    )
    booking = (await db.execute(stmt)).scalar_one_or_none()
    if not booking:
        raise HTTPException(404, "Booking not found")
    return booking


@router.post("/{booking_id}/cancel", response_model=BookingOut)
async def cancel_booking(
    booking_id: UUID,
    reason: str = Query(default="", max_length=500),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    booking = (
        await db.execute(
            select(Booking).where(Booking.id == booking_id, Booking.user_id == user.id)
        )
    ).scalar_one_or_none()
    if not booking:
        raise HTTPException(404, "Booking not found")

    await booking_service.cancel_booking(db, booking, reason)
    return await _fetch_booking_with_travellers(db, booking.id, user.id)