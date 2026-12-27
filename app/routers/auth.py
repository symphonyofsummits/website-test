"""Auth: signup, login, refresh, me."""
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.models import User
from app.models.enums import UserRole
from app.schemas.schemas import LoginIn, RefreshIn, SignupIn, TokenOut, UserOut
from app.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    get_current_user,
    hash_password,
    verify_password,
)
from app.services.audit_service import record_audit

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/signup", response_model=TokenOut, status_code=status.HTTP_201_CREATED)
async def signup(
    payload: SignupIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    existing_rows = (
        await db.execute(
            select(User).where(
                or_(User.email == payload.email, User.phone == payload.phone)
            )
        )
    ).scalars().all()
    if existing_rows:
        if any(u.email.lower() == str(payload.email).lower() for u in existing_rows):
            raise HTTPException(status.HTTP_409_CONFLICT, "Email already registered")
        raise HTTPException(status.HTTP_409_CONFLICT, "Phone number already registered")

    user = User(
        email=payload.email,
        phone=payload.phone,
        full_name=payload.full_name,
        password_hash=hash_password(payload.password),
        role=UserRole.CUSTOMER,
    )
    db.add(user)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        err_text = str(getattr(exc, "orig", exc)).lower()
        if "phone" in err_text:
            raise HTTPException(status.HTTP_409_CONFLICT, "Phone number already registered")
        raise HTTPException(status.HTTP_409_CONFLICT, "Email or phone already registered")

    await record_audit(
        db,
        action="auth.signup",
        user_id=user.id,
        entity="users",
        entity_id=user.id,
        after_data={"email": str(user.email), "role": user.role.value},
        request=request,
    )

    return TokenOut(
        access_token=create_access_token(user.id),
        refresh_token=create_refresh_token(user.id),
        expires_in=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )


@router.post("/login", response_model=TokenOut)
async def login(
    payload: LoginIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    email_norm = str(payload.email).strip().lower()
    user = (
        await db.execute(select(User).where(User.email == payload.email))
    ).scalar_one_or_none()

    if (
        not user
        or not user.password_hash
        or not verify_password(payload.password, user.password_hash)
    ):
        await record_audit(
            db,
            action="auth.login_failed",
            user_id=user.id if user else None,
            entity="users",
            entity_id=user.id if user else None,
            after_data={"email": email_norm, "reason": "bad_credentials"},
            request=request,
        )
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Invalid email or password"
        )

    if not user.is_active:
        await record_audit(
            db,
            action="auth.login_failed",
            user_id=user.id,
            entity="users",
            entity_id=user.id,
            after_data={"email": email_norm, "reason": "inactive"},
            request=request,
        )
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Invalid email or password"
        )

    await record_audit(
        db,
        action="auth.login",
        user_id=user.id,
        entity="users",
        entity_id=user.id,
        after_data={"email": email_norm, "role": user.role.value},
        request=request,
    )

    return TokenOut(
        access_token=create_access_token(user.id),
        refresh_token=create_refresh_token(user.id),
        expires_in=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )


@router.post("/refresh", response_model=TokenOut)
async def refresh(
    payload: RefreshIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    data = decode_token(payload.refresh_token)
    if data.get("type") != "refresh":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not a refresh token")

    raw_user_id = data.get("sub")
    try:
        user_id = UUID(str(raw_user_id))
    except (TypeError, ValueError):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Malformed token")

    user = (
        await db.execute(select(User).where(User.id == user_id))
    ).scalar_one_or_none()
    if not user or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User not found")

    await record_audit(
        db,
        action="auth.refresh",
        user_id=user.id,
        entity="users",
        entity_id=user.id,
        request=request,
    )

    return TokenOut(
        access_token=create_access_token(user.id),
        refresh_token=create_refresh_token(user.id),
        expires_in=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    )


@router.get("/me", response_model=UserOut)
async def me(user: User = Depends(get_current_user)):
    return user