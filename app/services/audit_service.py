import logging
from typing import Any, Optional
from uuid import UUID
from fastapi import Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


async def record_audit(
    db: AsyncSession,
    *,
    action: str,
    user_id: Optional[UUID] = None,
    entity: Optional[str] = None,
    entity_id: Optional[UUID] = None,
    before_data: Optional[dict[str, Any]] = None,
    after_data: Optional[dict[str, Any]] = None,
    request: Optional[Request] = None,
) -> None:
    ip = request.client.host if (request and request.client) else None
    ua = request.headers.get("user-agent") if request else None
    try:
        await db.execute(
            text("""
                INSERT INTO public.audit_log
                    (user_id, action, entity, entity_id, before_data, after_data, ip_address, user_agent)
                VALUES
                    (:user_id, :action, :entity, :entity_id,
                     CAST(:before_data AS jsonb), CAST(:after_data AS jsonb),
                     CAST(:ip AS inet), :ua)
            """),
            {
                "user_id": str(user_id) if user_id else None,
                "action": action,
                "entity": entity,
                "entity_id": str(entity_id) if entity_id else None,
                "before_data": _json_or_none(before_data),
                "after_data": _json_or_none(after_data),
                "ip": ip,
                "ua": ua,
            },
        )
    except Exception:
        logger.exception("Failed to write audit_log for action=%s", action)


def _json_or_none(obj: Optional[dict[str, Any]]) -> Optional[str]:
    if obj is None:
        return None
    import json
    return json.dumps(obj, default=str)