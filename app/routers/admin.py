"""Admin endpoints — trip/batch CRUD, bookings manifest, payments queue, leads, stats."""
from datetime import datetime, timezone
from decimal import Decimal
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.models import Batch, Booking, Lead, Payment, Trip, User
from app.models.enums import BookingStatus, LeadStatus, PaymentStatus
from app.schemas.schemas import (
    BatchCreate,
    BatchOut,
    LeadOut,
    TripCreate,
    TripDetailOut,
    TripUpdate,
)
from app.security import require_admin

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin)])


class BatchUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    total_seats: Optional[int] = Field(default=None, ge=1, le=1000)
    price_override: Optional[Decimal] = Field(default=None, ge=0)
    status: Optional[str] = None


def _enum_val(v):
    return v.value if hasattr(v, "value") else v


def _batch_to_out(batch: Batch) -> BatchOut:
    return BatchOut(
        id=batch.id,
        trip_id=batch.trip_id,
        batch_code=batch.batch_code,
        start_date=batch.start_date,
        end_date=batch.end_date,
        total_seats=batch.total_seats,
        booked_seats=batch.booked_seats,
        reserved_seats=batch.reserved_seats,
        price_override=batch.price_override,
        status=batch.status,
        seats_available=batch.seats_available,
    )


# ---------------- TRIPS ----------------
@router.get("/trips", response_model=List[TripDetailOut])
async def list_all_trips(db: AsyncSession = Depends(get_db)):
    stmt = select(Trip).order_by(Trip.created_at.desc())
    return (await db.execute(stmt)).scalars().all()


@router.post("/trips", response_model=TripDetailOut, status_code=201)
async def create_trip(
    payload: TripCreate,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    existing = (await db.execute(select(Trip).where(Trip.slug == payload.slug))).scalar_one_or_none()
    if existing:
        raise HTTPException(409, "Slug already in use")

    trip = Trip(**payload.model_dump(), created_by=admin.id)
    db.add(trip)
    await db.flush()
    return trip


@router.patch("/trips/{trip_id}", response_model=TripDetailOut)
async def update_trip(
    trip_id: UUID,
    payload: TripUpdate,
    db: AsyncSession = Depends(get_db),
):
    trip = (
        await db.execute(select(Trip).where(Trip.id == trip_id))
    ).scalar_one_or_none()
    if not trip:
        raise HTTPException(404, "Trip not found")

    non_nullable = {
        "title", "category", "scope", "country",
        "duration_days", "base_price", "discount_pct",
        "advance_amount", "gst_pct", "is_featured", "is_published",
    }
    for field, value in payload.model_dump(exclude_unset=True).items():
        if field in non_nullable and value is None:
            raise HTTPException(400, f"'{field}' cannot be null")
        setattr(trip, field, value)
    await db.flush()
    return trip


@router.post("/trips/{trip_id}/publish", response_model=TripDetailOut)
async def publish_trip(trip_id: UUID, db: AsyncSession = Depends(get_db)):
    trip = (await db.execute(select(Trip).where(Trip.id == trip_id))).scalar_one_or_none()
    if not trip:
        raise HTTPException(404, "Trip not found")
    trip.is_published = True
    trip.published_at = datetime.now(timezone.utc)
    await db.flush()
    return trip


# ---------------- BATCHES ----------------
@router.get("/trips/{trip_id}/batches", response_model=List[BatchOut])
async def list_trip_batches(trip_id: UUID, db: AsyncSession = Depends(get_db)):
    trip = (await db.execute(select(Trip.id).where(Trip.id == trip_id))).scalar_one_or_none()
    if not trip:
        raise HTTPException(404, "Trip not found")
    stmt = select(Batch).where(Batch.trip_id == trip_id).order_by(Batch.start_date.asc())
    batches = (await db.execute(stmt)).scalars().all()
    return [_batch_to_out(b) for b in batches]


@router.post("/batches", response_model=BatchOut, status_code=201)
async def create_batch(payload: BatchCreate, db: AsyncSession = Depends(get_db)):
    trip = (await db.execute(select(Trip.id).where(Trip.id == payload.trip_id))).scalar_one_or_none()
    if not trip:
        raise HTTPException(404, "Trip not found")
    batch = Batch(**payload.model_dump())
    db.add(batch)
    await db.flush()
    return _batch_to_out(batch)


@router.patch("/batches/{batch_id}", response_model=BatchOut)
async def update_batch(
    batch_id: UUID,
    payload: BatchUpdate,
    db: AsyncSession = Depends(get_db),
):
    batch = (
        await db.execute(
            select(Batch)
            .where(Batch.id == batch_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if not batch:
        raise HTTPException(404, "Batch not found")

    updates = payload.model_dump(exclude_unset=True)
    if "total_seats" in updates:
        if updates["total_seats"] is None:
            raise HTTPException(400, "'total_seats' cannot be null")
        min_required = int(batch.booked_seats or 0) + int(batch.reserved_seats or 0)
        if updates["total_seats"] < min_required:
            raise HTTPException(
                400,
                f"total_seats cannot be below booked + reserved ({min_required})",
            )
        batch.total_seats = updates["total_seats"]

    if "price_override" in updates:
        batch.price_override = updates["price_override"]

    if "status" in updates:
        if updates["status"] is None:
            raise HTTPException(400, "'status' cannot be null")
        raw_status = updates["status"].strip().lower()
        enum_cls = getattr(Batch.__table__.c.status.type, "enum_class", None)
        if enum_cls is not None:
            try:
                batch.status = enum_cls(raw_status)
            except ValueError:
                allowed = [e.value for e in enum_cls]
                raise HTTPException(400, f"Invalid status. Expected one of: {allowed}")
        else:
            batch.status = raw_status

    await db.flush()
    return _batch_to_out(batch)


# ---------------- PAYMENTS QUEUE ----------------
@router.get("/payments")
async def list_payments(
    status: Optional[PaymentStatus] = None,
    limit: int = Query(default=200, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(Payment).order_by(Payment.created_at.desc())
    if status:
        stmt = stmt.where(Payment.status == status.value)
    payments = (await db.execute(stmt.limit(limit))).scalars().all()
    if not payments:
        return []

    booking_ids = {p.booking_id for p in payments if p.booking_id}
    bookings_map = {}
    if booking_ids:
        rows = (await db.execute(select(Booking).where(Booking.id.in_(booking_ids)))).scalars().all()
        bookings_map = {b.id: b for b in rows}

    user_ids = {b.user_id for b in bookings_map.values() if b.user_id}
    trip_ids = {b.trip_id for b in bookings_map.values() if b.trip_id}
    batch_ids = {b.batch_id for b in bookings_map.values() if b.batch_id}

    users_map = (
        {u.id: u for u in (await db.execute(select(User).where(User.id.in_(user_ids)))).scalars().all()}
        if user_ids else {}
    )
    trips_map = (
        {t.id: t for t in (await db.execute(select(Trip).where(Trip.id.in_(trip_ids)))).scalars().all()}
        if trip_ids else {}
    )
    batches_map = (
        {bt.id: bt for bt in (await db.execute(select(Batch).where(Batch.id.in_(batch_ids)))).scalars().all()}
        if batch_ids else {}
    )

    out = []
    for p in payments:
        b = bookings_map.get(p.booking_id)
        u = users_map.get(b.user_id) if b else None
        t = trips_map.get(b.trip_id) if b else None
        bt = batches_map.get(b.batch_id) if b else None
        out.append({
            "id": str(p.id),
            "booking_id": str(p.booking_id),
            "booking_code": b.booking_code if b else None,
            "booking_status": _enum_val(b.status) if b else None,
            "booking_total": float(b.total_amount) if b and b.total_amount is not None else None,
            "booking_balance_due": float(b.balance_due) if b and b.balance_due is not None else None,
            "trip_title": t.title if t else None,
            "batch_code": bt.batch_code if bt else None,
            "start_date": bt.start_date.isoformat() if bt and bt.start_date else None,
            "customer_name": getattr(u, "full_name", None) if u else None,
            "customer_email": getattr(u, "email", None) if u else None,
            "customer_phone": getattr(u, "phone", None) if u else None,
            "amount": float(p.amount or 0),
            "method": _enum_val(p.method),
            "status": _enum_val(p.status),
            "is_advance": getattr(p, "is_advance", None),
            "upi_txn_ref": (
                getattr(p, "upi_txn_ref", None)
                or getattr(p, "gateway_txn_id", None)
                or getattr(p, "txn_ref", None)
            ),
            "upi_screenshot_url": getattr(p, "upi_screenshot_url", None),
            "invoice_number": getattr(p, "invoice_number", None),
            "failure_reason": getattr(p, "failure_reason", None),
            "created_at": p.created_at.isoformat() if p.created_at else None,
            "completed_at": p.completed_at.isoformat() if p.completed_at else None,
        })
    return out


# ---------------- BOOKINGS & TRAVELLER MANIFEST ----------------
@router.get("/bookings")
async def list_bookings(
    status: Optional[BookingStatus] = None,
    batch_id: Optional[UUID] = None,
    trip_id: Optional[UUID] = None,
    q: Optional[str] = None,
    limit: int = Query(default=200, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(Booking)
        .options(selectinload(Booking.travellers))
        .order_by(Booking.created_at.desc())
    )
    if status:
        stmt = stmt.where(Booking.status == status.value)
    if batch_id:
        stmt = stmt.where(Booking.batch_id == batch_id)
    if trip_id:
        stmt = stmt.where(Booking.trip_id == trip_id)
    if q and q.strip():
        stmt = stmt.where(Booking.booking_code.ilike(f"%{q.strip()}%"))

    bookings = (await db.execute(stmt.limit(limit))).scalars().all()
    if not bookings:
        return []

    booking_ids = [b.id for b in bookings]
    user_ids = {b.user_id for b in bookings if b.user_id}
    trip_ids = {b.trip_id for b in bookings if b.trip_id}
    batch_ids = {b.batch_id for b in bookings if b.batch_id}

    users_map = (
        {u.id: u for u in (await db.execute(select(User).where(User.id.in_(user_ids)))).scalars().all()}
        if user_ids else {}
    )
    trips_map = (
        {t.id: t for t in (await db.execute(select(Trip).where(Trip.id.in_(trip_ids)))).scalars().all()}
        if trip_ids else {}
    )
    batches_map = (
        {bt.id: bt for bt in (await db.execute(select(Batch).where(Batch.id.in_(batch_ids)))).scalars().all()}
        if batch_ids else {}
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

    out = []
    for b in bookings:
        u = users_map.get(b.user_id)
        t = trips_map.get(b.trip_id)
        bt = batches_map.get(b.batch_id)
        lp = latest_pay.get(b.id)
        out.append({
            "id": str(b.id),
            "booking_code": b.booking_code,
            "status": _enum_val(b.status),
            "trip_id": str(b.trip_id),
            "trip_title": t.title if t else None,
            "trip_slug": t.slug if t else None,
            "batch_id": str(b.batch_id),
            "batch_code": bt.batch_code if bt else None,
            "start_date": bt.start_date.isoformat() if bt and bt.start_date else None,
            "end_date": bt.end_date.isoformat() if bt and bt.end_date else None,
            "customer_name": getattr(u, "full_name", None) if u else None,
            "customer_email": getattr(u, "email", None) if u else None,
            "customer_phone": getattr(u, "phone", None) if u else None,
            "travellers_count": b.travellers_count,
            "base_amount": float(b.base_amount or 0),
            "discount_amount": float(b.discount_amount or 0),
            "gst_amount": float(b.gst_amount or 0),
            "total_amount": float(b.total_amount or 0),
            "advance_paid": float(b.advance_paid or 0),
            "balance_due": float(b.balance_due or 0),
            "pickup_point": b.pickup_point,
            "special_requests": b.special_requests,
            "cancellation_reason": b.cancellation_reason,
            "latest_payment_status": _enum_val(lp.status) if lp else None,
            "latest_payment_utr": (
                getattr(lp, "upi_txn_ref", None) or getattr(lp, "txn_ref", None)
                if lp else None
            ),
            "created_at": b.created_at.isoformat() if b.created_at else None,
            "confirmed_at": b.confirmed_at.isoformat() if b.confirmed_at else None,
            "cancelled_at": b.cancelled_at.isoformat() if b.cancelled_at else None,
            "travellers": [
                {
                    "id": str(tv.id),
                    "is_lead": bool(tv.is_lead),
                    "full_name": tv.full_name,
                    "age": tv.age,
                    "gender": _enum_val(tv.gender) if tv.gender else None,
                    "phone": tv.phone,
                    "email": tv.email,
                    "id_proof_type": _enum_val(tv.id_proof_type) if tv.id_proof_type else None,
                    "id_proof_number": tv.id_proof_number,
                    "blood_group": tv.blood_group,
                    "medical_conditions": tv.medical_conditions,
                    "emergency_contact_name": tv.emergency_contact_name,
                    "emergency_contact_phone": tv.emergency_contact_phone,
                }
                for tv in (b.travellers or [])
            ],
        })
    return out


# ---------------- LEADS ----------------
@router.get("/leads", response_model=List[LeadOut])
async def list_leads(
    status: Optional[LeadStatus] = None,
    db: AsyncSession = Depends(get_db),
):
    stmt = select(Lead).order_by(Lead.created_at.desc())
    if status:
        stmt = stmt.where(Lead.status == status.value)
    return (await db.execute(stmt.limit(200))).scalars().all()


@router.patch("/leads/{lead_id}", response_model=LeadOut)
async def update_lead(
    lead_id: UUID,
    status: Optional[LeadStatus] = None,
    notes: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    lead = (await db.execute(select(Lead).where(Lead.id == lead_id))).scalar_one_or_none()
    if not lead:
        raise HTTPException(404, "Lead not found")
    if status:
        lead.status = status.value
    if notes is not None:
        lead.notes = notes
    await db.flush()
    return lead


# ---------------- DASHBOARD ----------------
@router.get("/stats")
async def dashboard_stats(db: AsyncSession = Depends(get_db)):
    bookings_total = (await db.execute(select(func.count(Booking.id)))).scalar()
    bookings_confirmed = (await db.execute(
        select(func.count(Booking.id)).where(Booking.status == BookingStatus.CONFIRMED.value)
    )).scalar()
    revenue = (await db.execute(
        select(func.coalesce(func.sum(Payment.amount), 0))
        .where(Payment.status == PaymentStatus.SUCCESS.value)
    )).scalar()
    leads_new = (await db.execute(
        select(func.count(Lead.id)).where(Lead.status == LeadStatus.NEW.value)
    )).scalar()
    pending_payments = (await db.execute(
        select(func.count(Payment.id)).where(Payment.status == PaymentStatus.PROCESSING.value)
    )).scalar()

    return {
        "bookings_total": bookings_total,
        "bookings_confirmed": bookings_confirmed,
        "revenue_inr": float(revenue or 0),
        "leads_new": leads_new,
        "pending_payment_verifications": pending_payments,
    }