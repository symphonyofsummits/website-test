"""Releases reserved seats on abandoned PENDING bookings."""
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Booking, Payment
from app.models.enums import BookingStatus, PaymentStatus
from app.services import booking_service

logger = logging.getLogger(__name__)


async def expire_stale_bookings(db: AsyncSession, ttl_minutes: int = 30) -> int:
    """Cancel stale PENDING bookings that have no submitted/completed payment."""
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=ttl_minutes)

    has_active_payment = exists(
        select(Payment.id).where(
            Payment.booking_id == Booking.id,
            Payment.status.in_([PaymentStatus.PROCESSING, PaymentStatus.SUCCESS]),
        )
    )

    stmt = (
        select(Booking)
        .where(
            Booking.status == BookingStatus.PENDING,
            Booking.created_at < cutoff,
            ~has_active_payment,
        )
        .with_for_update(skip_locked=True)
    )
    stale = (await db.execute(stmt)).scalars().all()
    if not stale:
        return 0

    for booking in stale:
        await booking_service.cancel_booking(
            db, booking, reason=f"Auto-expired after {ttl_minutes}m without payment"
        )
    logger.info("Expired %d stale pending booking(s)", len(stale))
    return len(stale)