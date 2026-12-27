"""Admin endpoints — trip/batch CRUD, bookings manifest, payments queue, leads, stats."""
from datetime import datetime, timezone
from decimal import Decimal
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, text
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
from app.services.audit_service import record_audit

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
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    existing = (await db.execute(select(Trip).where(Trip.slug == payload.slug))).scalar_one_or_none()
    if existing:
        raise HTTPException(409, "Slug already in use")

    trip = Trip(**payload.model_dump(), created_by=admin.id)
    db.add(trip)
    await db.flush()
    await record_audit(
        db,
        action="admin.trip_create",
        user_id=admin.id,
        entity="trips",
        entity_id=trip.id,
        after_data={"slug": trip.slug, "title": trip.title, "is_published": trip.is_published},
        request=request,
    )
    return trip


@router.patch("/trips/{trip_id}", response_model=TripDetailOut)
async def update_trip(
    trip_id: UUID,
    payload: TripUpdate,
    request: Request,
    admin: User = Depends(require_admin),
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
    updates = payload.model_dump(exclude_unset=True)
    before_data = {k: getattr(trip, k) for k in updates}
    for field, value in updates.items():
        if field in non_nullable and value is None:
            raise HTTPException(400, f"'{field}' cannot be null")
        setattr(trip, field, value)
    await db.flush()
    await record_audit(
        db,
        action="admin.trip_update",
        user_id=admin.id,
        entity="trips",
        entity_id=trip.id,
        before_data=before_data,
        after_data=updates,
        request=request,
    )
    return trip


@router.post("/trips/{trip_id}/publish", response_model=TripDetailOut)
async def publish_trip(
    trip_id: UUID,
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    trip = (await db.execute(select(Trip).where(Trip.id == trip_id))).scalar_one_or_none()
    if not trip:
        raise HTTPException(404, "Trip not found")
    before_pub = bool(trip.is_published)
    trip.is_published = True
    trip.published_at = datetime.now(timezone.utc)
    await db.flush()
    await record_audit(
        db,
        action="admin.trip_publish",
        user_id=admin.id,
        entity="trips",
        entity_id=trip.id,
        before_data={"is_published": before_pub},
        after_data={"is_published": True},
        request=request,
    )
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
async def create_batch(
    payload: BatchCreate,
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    trip = (await db.execute(select(Trip.id).where(Trip.id == payload.trip_id))).scalar_one_or_none()
    if not trip:
        raise HTTPException(404, "Trip not found")
    batch = Batch(**payload.model_dump())
    db.add(batch)
    await db.flush()
    await record_audit(
        db,
        action="admin.batch_create",
        user_id=admin.id,
        entity="batches",
        entity_id=batch.id,
        after_data={"trip_id": str(batch.trip_id), "total_seats": batch.total_seats},
        request=request,
    )
    return _batch_to_out(batch)


@router.patch("/batches/{batch_id}", response_model=BatchOut)
async def update_batch(
    batch_id: UUID,
    payload: BatchUpdate,
    request: Request,
    admin: User = Depends(require_admin),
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
    before_data = {
        "total_seats": batch.total_seats,
        "price_override": batch.price_override,
        "status": _enum_val(batch.status),
    }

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
    await record_audit(
        db,
        action="admin.batch_update",
        user_id=admin.id,
        entity="batches",
        entity_id=batch.id,
        before_data=before_data,
        after_data={
            "total_seats": batch.total_seats,
            "price_override": batch.price_override,
            "status": _enum_val(batch.status),
        },
        request=request,
    )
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
        pattern = f"%{q.strip()}%"
        stmt = stmt.join(User, User.id == Booking.user_id).where(
            Booking.booking_code.ilike(pattern)
            | User.email.ilike(pattern)
            | User.full_name.ilike(pattern)
            | func.coalesce(User.phone, "").ilike(pattern)
        )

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
    request: Request,
    status: Optional[LeadStatus] = None,
    notes: Optional[str] = None,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    lead = (await db.execute(select(Lead).where(Lead.id == lead_id))).scalar_one_or_none()
    if not lead:
        raise HTTPException(404, "Lead not found")
    before_data = {"status": _enum_val(lead.status), "notes": lead.notes}
    if status:
        lead.status = status.value
    if notes is not None:
        lead.notes = notes
    await db.flush()
    await record_audit(
        db,
        action="admin.lead_update",
        user_id=admin.id,
        entity="leads",
        entity_id=lead.id,
        before_data=before_data,
        after_data={"status": _enum_val(lead.status), "notes": lead.notes},
        request=request,
    )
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


class RefundIn(BaseModel):
    amount: Decimal = Field(..., gt=0)
    reason: str = Field(default="", max_length=500)
    mark_processed: bool = False


@router.post("/payments/{payment_id}/refund")
async def refund_payment(
    payment_id: UUID,
    payload: RefundIn,
    request: Request,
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
    if PaymentStatus(payment.status) not in (
        PaymentStatus.SUCCESS,
        PaymentStatus.PARTIALLY_REFUNDED,
    ):
        raise HTTPException(400, "Only succeeded or partially refunded payments can be refunded")

    refunded_so_far = Decimal(
        str(
            (
                await db.execute(
                    text("""
                        SELECT COALESCE(SUM(amount), 0)
                        FROM public.refunds
                        WHERE payment_id = :pid AND status != 'rejected'
                    """),
                    {"pid": str(payment.id)},
                )
            ).scalar()
            or 0
        )
    )
    payment_amt = Decimal(str(payment.amount))
    refund_amt = Decimal(str(payload.amount)).quantize(Decimal("0.01"))
    if refunded_so_far + refund_amt > payment_amt:
        raise HTTPException(400, "Refund amount exceeds remaining refundable payment balance")

    status_val = "processed" if payload.mark_processed else "requested"
    refund_id = (
        await db.execute(
            text("""
                INSERT INTO public.refunds
                    (booking_id, payment_id, amount, reason, status, requested_by, approved_by, processed_at)
                VALUES
                    (:bid, :pid, :amt, :reason, CAST(:st AS refund_status), :req_by, :app_by,
                     CASE WHEN :st = 'processed' THEN NOW() ELSE NULL END)
                RETURNING id
            """),
            {
                "bid": str(payment.booking_id),
                "pid": str(payment.id),
                "amt": str(refund_amt),
                "reason": (payload.reason or "").strip(),
                "st": status_val,
                "req_by": str(admin.id),
                "app_by": str(admin.id) if payload.mark_processed else None,
            },
        )
    ).scalar_one()

    new_status = (
        PaymentStatus.REFUNDED
        if (refunded_so_far + refund_amt) >= payment_amt
        else PaymentStatus.PARTIALLY_REFUNDED
    )
    payment.status = new_status
    await db.flush()

    await record_audit(
        db,
        action="payment.refund",
        user_id=admin.id,
        entity="refunds",
        entity_id=refund_id,
        after_data={
            "payment_id": str(payment.id),
            "booking_id": str(payment.booking_id),
            "amount": str(refund_amt),
            "status": status_val,
            "payment_status": new_status.value,
        },
        request=request,
    )
    return {
        "refund_id": str(refund_id),
        "payment_id": str(payment.id),
        "refund_status": status_val,
        "payment_status": new_status.value,
        "refunded_total": float(refunded_so_far + refund_amt),
    }


@router.get("/reconciliation")
async def reconcile_ledger(db: AsyncSession = Depends(get_db)):
    seat_drift = (
        await db.execute(
            text("""
                SELECT b.id AS batch_id, b.batch_code, b.reserved_seats, b.booked_seats,
                       COALESCE(SUM(CASE WHEN bk.status = 'pending' THEN bk.travellers_count ELSE 0 END), 0) AS expected_reserved,
                       COALESCE(SUM(CASE WHEN bk.status = 'confirmed' THEN bk.travellers_count ELSE 0 END), 0) AS expected_booked
                FROM public.batches b
                LEFT JOIN public.bookings bk ON bk.batch_id = b.id
                GROUP BY b.id
                HAVING b.reserved_seats != COALESCE(SUM(CASE WHEN bk.status = 'pending' THEN bk.travellers_count ELSE 0 END), 0)
                    OR b.booked_seats != COALESCE(SUM(CASE WHEN bk.status = 'confirmed' THEN bk.travellers_count ELSE 0 END), 0)
            """)
        )
    ).mappings().all()

    payment_drift = (
        await db.execute(
            text("""
                SELECT bk.id AS booking_id, bk.booking_code, bk.advance_paid,
                       COALESCE(SUM(p.amount) FILTER (WHERE p.status = 'success'), 0) AS paid_sum
                FROM public.bookings bk
                LEFT JOIN public.payments p ON p.booking_id = bk.id
                GROUP BY bk.id
                HAVING bk.advance_paid != COALESCE(SUM(p.amount) FILTER (WHERE p.status = 'success'), 0)
            """)
        )
    ).mappings().all()

    cancelled_paid = (
        await db.execute(
            text("""
                SELECT p.id AS payment_id, p.amount, bk.booking_code
                FROM public.payments p
                JOIN public.bookings bk ON bk.id = p.booking_id
                WHERE p.status = 'success' AND bk.status = 'cancelled'
            """)
        )
    ).mappings().all()

    return {
        "seat_drift": [dict(r) for r in seat_drift],
        "payment_drift": [dict(r) for r in payment_drift],
        "cancelled_bookings_with_paid_payments": [dict(r) for r in cancelled_paid],
    }


class UserStatusUpdate(BaseModel):
    is_active: bool


@router.get("/users")
async def list_users(
    q: Optional[str] = None,
    status_filter: str = Query(default="all", alias="status"),
    limit: int = Query(default=200, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    where_clauses = []
    params: dict = {"limit": limit}

    st = (status_filter or "all").strip().lower()
    if st == "active":
        where_clauses.append("u.is_active = TRUE")
    elif st in ("inactive", "deactivated"):
        where_clauses.append("u.is_active = FALSE")
    elif st == "deleted":
        where_clauses.append("u.deleted_at IS NOT NULL")

    if q and q.strip():
        params["q"] = f"%{q.strip()}%"
        where_clauses.append(
            "(u.email ILIKE :q OR u.full_name ILIKE :q OR COALESCE(u.phone, '') ILIKE :q)"
        )

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

    rows = (
        await db.execute(
            text(f"""
                SELECT
                    u.id,
                    u.email,
                    u.phone,
                    u.full_name,
                    u.role::text AS role,
                    u.is_active,
                    u.email_verified_at,
                    u.created_at,
                    u.deleted_at,
                    COALESCE(al.login_count, 0) AS login_count,
                    al.last_login_at,
                    COALESCE(bk.bookings_count, 0) AS bookings_count,
                    COALESCE(bk.confirmed_count, 0) AS confirmed_bookings_count,
                    COALESCE(gr.rentals_count, 0) AS rentals_count
                FROM public.users u
                LEFT JOIN (
                    SELECT user_id,
                           COUNT(*) AS login_count,
                           MAX(created_at) AS last_login_at
                    FROM public.audit_log
                    WHERE action = 'auth.login'
                    GROUP BY user_id
                ) al ON al.user_id = u.id
                LEFT JOIN (
                    SELECT user_id,
                           COUNT(*) AS bookings_count,
                           COUNT(*) FILTER (WHERE status = 'confirmed') AS confirmed_count
                    FROM public.bookings
                    GROUP BY user_id
                ) bk ON bk.user_id = u.id
                LEFT JOIN (
                    SELECT user_id, COUNT(*) AS rentals_count
                    FROM public.gear_rentals
                    GROUP BY user_id
                ) gr ON gr.user_id = u.id
                {where_sql}
                ORDER BY u.created_at DESC
                LIMIT :limit
            """),
            params,
        )
    ).mappings().all()

    return [
        {
            "id": str(r["id"]),
            "email": r["email"],
            "phone": r["phone"],
            "full_name": r["full_name"],
            "role": r["role"],
            "is_active": bool(r["is_active"]),
            "email_verified": r["email_verified_at"] is not None,
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            "deleted_at": r["deleted_at"].isoformat() if r["deleted_at"] else None,
            "login_count": int(r["login_count"] or 0),
            "last_login_at": r["last_login_at"].isoformat() if r["last_login_at"] else None,
            "bookings_count": int(r["bookings_count"] or 0),
            "confirmed_bookings_count": int(r["confirmed_bookings_count"] or 0),
            "rentals_count": int(r["rentals_count"] or 0),
        }
        for r in rows
    ]


@router.get("/users/{user_id}")
async def get_user_detail(user_id: UUID, db: AsyncSession = Depends(get_db)):
    user = (
        await db.execute(select(User).where(User.id == user_id))
    ).scalar_one_or_none()
    if not user:
        raise HTTPException(404, "User not found")

    bookings = (
        await db.execute(
            text("""
                SELECT b.id, b.booking_code, b.status::text AS status,
                       b.travellers_count, b.total_amount, b.advance_paid, b.balance_due,
                       b.created_at, t.title AS trip_title,
                       bt.start_date, bt.end_date
                FROM public.bookings b
                LEFT JOIN public.trips t ON t.id = b.trip_id
                LEFT JOIN public.batches bt ON bt.id = b.batch_id
                WHERE b.user_id = :uid
                ORDER BY b.created_at DESC
            """),
            {"uid": str(user_id)},
        )
    ).mappings().all()

    rentals = (
        await db.execute(
            text("""
                SELECT r.id, r.rental_code, r.status::text AS status,
                       r.start_date, r.end_date, r.total_rent, r.total_deposit,
                       r.created_at,
                       COALESCE(
                           string_agg(COALESCE(g.name, 'Gear') || ' × ' || ri.quantity, ', '),
                           ''
                       ) AS items_summary
                FROM public.gear_rentals r
                LEFT JOIN public.gear_rental_items ri ON ri.rental_id = r.id
                LEFT JOIN public.gear_items g ON g.id = ri.gear_item_id
                WHERE r.user_id = :uid
                GROUP BY r.id
                ORDER BY r.created_at DESC
            """),
            {"uid": str(user_id)},
        )
    ).mappings().all()

    logins = (
        await db.execute(
            text("""
                SELECT action, ip_address::text AS ip_address, user_agent, created_at
                FROM public.audit_log
                WHERE user_id = :uid
                  AND action IN ('auth.signup', 'auth.login', 'auth.login_failed', 'auth.refresh')
                ORDER BY created_at DESC
                LIMIT 25
            """),
            {"uid": str(user_id)},
        )
    ).mappings().all()

    return {
        "user": {
            "id": str(user.id),
            "email": user.email,
            "phone": user.phone,
            "full_name": user.full_name,
            "role": _enum_val(user.role),
            "is_active": bool(user.is_active),
            "created_at": user.created_at.isoformat() if user.created_at else None,
            "deleted_at": user.deleted_at.isoformat() if user.deleted_at else None,
        },
        "bookings": [dict(r) for r in bookings],
        "rentals": [dict(r) for r in rentals],
        "auth_events": [dict(r) for r in logins],
    }


@router.patch("/users/{user_id}/status")
async def update_user_status(
    user_id: UUID,
    payload: UserStatusUpdate,
    request: Request,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    if user_id == admin.id and not payload.is_active:
        raise HTTPException(400, "You cannot deactivate your own admin account")

    user = (
        await db.execute(
            select(User).where(User.id == user_id).with_for_update()
        )
    ).scalar_one_or_none()
    if not user:
        raise HTTPException(404, "User not found")

    if not payload.is_active and _enum_val(user.role) == "super_admin":
        other_super_admins = (
            await db.execute(
                text("""
                    SELECT COUNT(*) FROM public.users
                    WHERE role = 'super_admin' AND is_active = TRUE AND id != :uid
                """),
                {"uid": str(user.id)},
            )
        ).scalar() or 0
        if other_super_admins == 0:
            raise HTTPException(400, "Cannot deactivate the last active super_admin account")

    before_active = bool(user.is_active)
    user.is_active = bool(payload.is_active)
    user.deleted_at = None if payload.is_active else datetime.now(timezone.utc)
    await db.flush()

    await record_audit(
        db,
        action="admin.user_status_change",
        user_id=admin.id,
        entity="users",
        entity_id=user.id,
        before_data={"is_active": before_active},
        after_data={"is_active": bool(user.is_active), "email": str(user.email)},
        request=request,
    )
    return {
        "id": str(user.id),
        "email": user.email,
        "is_active": bool(user.is_active),
        "deleted_at": user.deleted_at.isoformat() if user.deleted_at else None,
    }


@router.get("/audit-logs")
async def list_audit_logs(
    action: Optional[str] = None,
    entity: Optional[str] = None,
    user_id: Optional[UUID] = None,
    limit: int = Query(default=200, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    where_clauses = []
    params: dict = {"limit": limit}
    if action and action.strip():
        params["action"] = action.strip()
        where_clauses.append("action = :action")
    if entity and entity.strip():
        params["entity"] = entity.strip()
        where_clauses.append("entity = :entity")
    if user_id:
        params["user_id"] = str(user_id)
        where_clauses.append("user_id = :user_id")
    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

    rows = (
        await db.execute(
            text(f"""
                SELECT id, user_id, action, entity, entity_id,
                       before_data, after_data, ip_address::text AS ip_address,
                       user_agent, created_at
                FROM public.audit_log
                {where_sql}
                ORDER BY created_at DESC
                LIMIT :limit
            """),
            params,
        )
    ).mappings().all()

    return [
        {
            "id": r["id"],
            "user_id": str(r["user_id"]) if r["user_id"] else None,
            "action": r["action"],
            "entity": r["entity"],
            "entity_id": str(r["entity_id"]) if r["entity_id"] else None,
            "before_data": r["before_data"],
            "after_data": r["after_data"],
            "ip_address": r["ip_address"],
            "user_agent": r["user_agent"],
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
        }
        for r in rows
    ]