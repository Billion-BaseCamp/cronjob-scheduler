"""Replace the current Jurisdiction Details row for one client."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from nucleus.models.portal_automation import ClientJurisdiction
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

_FIELDS = (
    "area_code",
    "ao_type",
    "ao_number",
    "range_code",
    "jurisdiction",
    "email_id",
    "building_name",
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    return text or None


async def remember_client_jurisdiction(
    db: AsyncSession,
    *,
    client_id: UUID,
    job_id: UUID,
    details: dict[str, object],
) -> None:
    """Upsert the assessing officer the dashboard shows.

    A blank read does not replace a row that already has an answer.
    """
    area_code = _text(details.get("area_code"))
    jurisdiction = _text(details.get("jurisdiction"))
    if not area_code or not jurisdiction:
        return
    values = {key: _text(details.get(key)) for key in _FIELDS}
    row = (
        await db.execute(
            select(ClientJurisdiction).where(ClientJurisdiction.client_id == client_id)
        )
    ).scalar_one_or_none()
    if row is None:
        db.add(
            ClientJurisdiction(
                client_id=client_id,
                job_id=job_id,
                fetched_at=_now(),
                **values,
            )
        )
    else:
        for key, value in values.items():
            setattr(row, key, value)
        row.job_id = job_id
        row.fetched_at = _now()
    await db.flush()
