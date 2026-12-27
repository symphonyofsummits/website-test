"""Equipment catalog & rentals — customer and admin routers."""
import secrets
from datetime import datetime, timezone
from decimal import Decimal
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.models import Booking, GearItem, GearRental, GearRentalItem, User
from app.models.enums import GearCategory, RentalStatus
from app.schemas.schemas import (
    GearItemCreate,
    GearItemOut,
    GearItemUpdate,
    GearRentalCreate,
    GearRentalItemOut,
    GearRentalOut,
    GearRentalStatusUpdate,
)
from app.security import get_current_user, require_admin

router = APIRouter(prefix="/gear", tags=["gear"])
admin_router = APIRouter(
    prefix="/admin/gear",
    tags=["admin-gear"],
    dependencies=[Depends(require_admin)],
)

STOCK_HOLDING_STATUSES = {
    RentalStatus.RESERVED.value,
    RentalStatus.PICKED_UP.value,
    RentalStatus.IN_USE.value,
    RentalStatus.OVERDUE.value,
}
TERMINAL_RELEASE_STATUSES = {
    RentalStatus.RETURNED.value,
    RentalStatus.CANCELLED.value,
}


class GearRentalItemRichOut(GearRentalItemOut):
    gear_name: Optional[str] = None
    gear_sku: Optional[str] = None


class GearRentalRichOut(GearRentalOut):
    items: List[GearRentalItemRichOut] = []


def _gen_rental_code() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    return f"GR-{stamp}-{secrets.token_hex(3).upper()}"


def _calc_line_rent(item: GearItem, days: int, qty: int) -> Decimal:
    if item.weekly_rent is not None and days >= 7:
        weeks, rem = divmod(days, 7)
        per_unit = (Decimal(item.weekly_rent) * weeks) + (Decimal(item.daily_rent) * rem)
    else:
        per_unit = Decimal(item.daily_rent) * days
    return (per_unit * qty).quantize(Decimal("0.01"))


async def _restore_stock(db: AsyncSession, rental: GearRental) -> None:
    qty_by_item: dict[UUID, int] = {}
    for line in rental.items:
        qty_by_item[line.gear_item_id] = qty_by_item.get(line.gear_item_id, 0) + line.quantity

    if not qty_by_item:
        return

    locked = (
        await db.execute(
            select(GearItem)
            .where(GearItem.id.in_(sorted(qty_by_item.keys(), key=str)))
            .order_by(GearItem.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalars().all()
    for g in locked:
        g.available_stock = min(g.available_stock + qty_by_item[g.id], g.total_stock)


async def _enrich_rentals(
    db: AsyncSession,
    rentals: List[GearRental],
    gear_map: Optional[dict[UUID, GearItem]] = None,
) -> List[GearRentalRichOut]:
    """Attach gear_name and gear_sku to rental items (including inactive/retired gear)."""
    if not rentals:
        return []

    if gear_map is None:
        gear_ids = {
            line.gear_item_id
            for r in rentals
            for line in (r.items or [])
            if line.gear_item_id
        }
        gear_map = (
            {
                g.id: g
                for g in (
                    await db.execute(select(GearItem).where(GearItem.id.in_(gear_ids)))
                ).scalars().all()
            }
            if gear_ids
            else {}
        )

    out: List[GearRentalRichOut] = []
    for r in rentals:
        base = GearRentalOut.model_validate(r).model_dump(exclude={"items"})
        rich_items: List[GearRentalItemRichOut] = []
        for line in (r.items or []):
            g = gear_map.get(line.gear_item_id)
            item_data = GearRentalItemOut.model_validate(line).model_dump()
            rich_items.append(
                GearRentalItemRichOut(
                    **item_data,
                    gear_name=g.name if g else None,
                    gear_sku=g.sku if g else None,
                )
            )
        out.append(GearRentalRichOut(**base, items=rich_items))
    return out


# ---------------- PUBLIC / CUSTOMER ----------------
@router.get("", response_model=List[GearItemOut])
async def list_gear(
    db: AsyncSession = Depends(get_db),
    category: Optional[GearCategory] = None,
    search: Optional[str] = None,
    in_stock_only: bool = False,
):
    stmt = select(GearItem).where(GearItem.is_active.is_(True))
    if category:
        stmt = stmt.where(GearItem.category == category.value)
    if in_stock_only:
        stmt = stmt.where(GearItem.available_stock > 0)
    if search:
        pat = f"%{search.lower()}%"
        stmt = stmt.where(
            or_(func.lower(GearItem.name).like(pat), func.lower(GearItem.brand).like(pat))
        )
    stmt = stmt.order_by(GearItem.category, GearItem.name)
    return (await db.execute(stmt)).scalars().all()


@router.post("/rentals", response_model=GearRentalRichOut, status_code=status.HTTP_201_CREATED)
async def create_rental(
    payload: GearRentalCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if payload.booking_id:
        booking = (
            await db.execute(
                select(Booking).where(
                    Booking.id == payload.booking_id,
                    Booking.user_id == user.id,
                )
            )
        ).scalar_one_or_none()
        if not booking:
            raise HTTPException(404, "Booking not found for this user")

    # Merge duplicate gear_item_ids in the same request
    qty_map: dict[UUID, int] = {}
    for line in payload.items:
        qty_map[line.gear_item_id] = qty_map.get(line.gear_item_id, 0) + line.quantity

    ordered_ids = sorted(qty_map.keys(), key=str)
    gear_rows = (
        await db.execute(
            select(GearItem)
            .where(GearItem.id.in_(ordered_ids), GearItem.is_active.is_(True))
            .order_by(GearItem.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalars().all()
    gear_by_id = {g.id: g for g in gear_rows}

    missing = [str(gid) for gid in ordered_ids if gid not in gear_by_id]
    if missing:
        raise HTTPException(404, f"Gear item(s) not found or inactive: {', '.join(missing)}")

    days = (payload.end_date - payload.start_date).days + 1
    total_rent = Decimal("0.00")
    total_deposit = Decimal("0.00")

    for gid in ordered_ids:
        item = gear_by_id[gid]
        qty = qty_map[gid]
        if item.available_stock < qty:
            raise HTTPException(
                409, f"Not enough stock for '{item.name}' (available: {item.available_stock})"
            )
        item.available_stock -= qty
        total_rent += _calc_line_rent(item, days, qty)
        total_deposit += (Decimal(item.deposit) * qty).quantize(Decimal("0.01"))

    rental = GearRental(
        rental_code=_gen_rental_code(),
        user_id=user.id,
        booking_id=payload.booking_id,
        start_date=payload.start_date,
        end_date=payload.end_date,
        total_rent=total_rent,
        total_deposit=total_deposit,
        status=RentalStatus.RESERVED,
        pickup_notes=payload.pickup_notes,
    )
    db.add(rental)
    await db.flush()

    for gid in ordered_ids:
        item = gear_by_id[gid]
        db.add(
            GearRentalItem(
                rental_id=rental.id,
                gear_item_id=item.id,
                quantity=qty_map[gid],
                unit_rent=item.daily_rent,
                unit_deposit=item.deposit,
            )
        )
    await db.flush()

    stmt = (
        select(GearRental)
        .options(selectinload(GearRental.items))
        .where(GearRental.id == rental.id)
        .execution_options(populate_existing=True)
    )
    created = (await db.execute(stmt)).scalar_one()
    return (await _enrich_rentals(db, [created], gear_map=gear_by_id))[0]


@router.get("/rentals/me", response_model=List[GearRentalRichOut])
async def my_rentals(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(GearRental)
        .options(selectinload(GearRental.items))
        .where(GearRental.user_id == user.id)
        .order_by(GearRental.created_at.desc())
    )
    rentals = (await db.execute(stmt)).scalars().all()
    return await _enrich_rentals(db, rentals)


@router.post("/rentals/{rental_id}/cancel", response_model=GearRentalRichOut)
async def cancel_my_rental(
    rental_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    rental = (
        await db.execute(
            select(GearRental)
            .options(selectinload(GearRental.items))
            .where(GearRental.id == rental_id, GearRental.user_id == user.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if not rental:
        raise HTTPException(404, "Rental not found")
    current_status = RentalStatus(rental.status)
    if current_status != RentalStatus.RESERVED:
        raise HTTPException(400, f"Cannot cancel a rental in '{current_status.value}' state")

    await _restore_stock(db, rental)
    rental.status = RentalStatus.CANCELLED
    await db.flush()
    return (await _enrich_rentals(db, [rental]))[0]


@router.get("/{gear_id}", response_model=GearItemOut)
async def gear_detail(gear_id: UUID, db: AsyncSession = Depends(get_db)):
    item = (
        await db.execute(
            select(GearItem).where(GearItem.id == gear_id, GearItem.is_active.is_(True))
        )
    ).scalar_one_or_none()
    if not item:
        raise HTTPException(404, "Gear item not found")
    return item


# ---------------- ADMIN ----------------
@admin_router.get("", response_model=List[GearItemOut])
async def admin_list_gear(db: AsyncSession = Depends(get_db)):
    stmt = select(GearItem).order_by(GearItem.created_at.desc())
    return (await db.execute(stmt)).scalars().all()


@admin_router.post("", response_model=GearItemOut, status_code=status.HTTP_201_CREATED)
async def admin_create_gear(
    payload: GearItemCreate,
    db: AsyncSession = Depends(get_db),
):
    existing = (
        await db.execute(select(GearItem).where(GearItem.sku == payload.sku))
    ).scalar_one_or_none()
    if existing:
        raise HTTPException(409, f"SKU '{payload.sku}' already exists")

    avail = payload.available_stock if payload.available_stock is not None else payload.total_stock
    if avail > payload.total_stock:
        raise HTTPException(400, "available_stock cannot exceed total_stock")

    data = payload.model_dump()
    data["available_stock"] = avail
    item = GearItem(**data)
    db.add(item)
    await db.flush()
    return item


@admin_router.get("/rentals", response_model=List[GearRentalRichOut])
async def admin_list_rentals(
    status_filter: Optional[RentalStatus] = Query(None, alias="status"),
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(GearRental)
        .options(selectinload(GearRental.items))
        .order_by(GearRental.created_at.desc())
    )
    if status_filter:
        stmt = stmt.where(GearRental.status == status_filter.value)
    rentals = (await db.execute(stmt.limit(200))).scalars().all()
    return await _enrich_rentals(db, rentals)


@admin_router.patch("/rentals/{rental_id}", response_model=GearRentalRichOut)
async def admin_update_rental(
    rental_id: UUID,
    payload: GearRentalStatusUpdate,
    db: AsyncSession = Depends(get_db),
):
    rental = (
        await db.execute(
            select(GearRental)
            .options(selectinload(GearRental.items))
            .where(GearRental.id == rental_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if not rental:
        raise HTTPException(404, "Rental not found")

    old_status = RentalStatus(rental.status).value
    new_status = payload.status.value

    if old_status in TERMINAL_RELEASE_STATUSES and new_status != old_status:
        raise HTTPException(400, f"Cannot change rental status from '{old_status}'")

    if old_status in STOCK_HOLDING_STATUSES and new_status in TERMINAL_RELEASE_STATUSES:
        await _restore_stock(db, rental)

    rental.status = payload.status
    if payload.return_notes is not None:
        rental.return_notes = payload.return_notes
    if payload.damage_charges is not None:
        rental.damage_charges = payload.damage_charges
    await db.flush()
    return (await _enrich_rentals(db, [rental]))[0]


@admin_router.patch("/{gear_id}", response_model=GearItemOut)
async def admin_update_gear(
    gear_id: UUID,
    payload: GearItemUpdate,
    db: AsyncSession = Depends(get_db),
):
    item = (
        await db.execute(
            select(GearItem)
            .where(GearItem.id == gear_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if not item:
        raise HTTPException(404, "Gear item not found")

    updates = payload.model_dump(exclude_unset=True)
    non_nullable = {
        "name", "category", "daily_rent", "deposit",
        "total_stock", "available_stock", "is_active",
    }
    for field, value in updates.items():
        if field in non_nullable and value is None:
            raise HTTPException(400, f"'{field}' cannot be null")

    new_total = updates.get("total_stock", item.total_stock)
    new_avail = updates.get("available_stock", item.available_stock)
    if new_avail > new_total:
        raise HTTPException(400, "available_stock cannot exceed total_stock")

    for field, value in updates.items():
        setattr(item, field, value)
    await db.flush()
    return item