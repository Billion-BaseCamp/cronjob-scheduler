"""Replace the current foreign-assets row for one client and calendar year."""

from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timezone
from typing import Any
from uuid import UUID

from nucleus.models.portal_automation import (
    ClientForeignAssetRow,
    ClientForeignAssetYear,
    PortalAutomationJob,
)
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.portal.evidence import PdfUploadError, _delete_object, download_pdf
from app.portal.foreign_asset_parse import (
    ForeignAssetParseError,
    ParsedForeignAssetPdf,
    parse_foreign_asset_pdf,
)
from app.portal.foreign_assets import foreign_assets_password, normalize_pan

logger = logging.getLogger(__name__)

_KEEP_STATUSES = frozenset({"downloaded", "no_data", "year_not_in_dropdown"})
PARSE_PENDING = "pending"
PARSE_READY = "ready"
PARSE_FAILED = "failed"
PARSE_NO_DATA = "no_data"


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def keys_to_replace(
    db: AsyncSession, client_id: UUID, calendar_year: int, keep: str
) -> list[str]:
    """Older S3 keys for this year, including copies stored on past jobs."""
    found: list[str] = []
    current = await year_row(db, client_id, calendar_year)
    if current is not None and current.s3_key and current.s3_key != keep:
        found.append(current.s3_key)

    jobs = (
        (
            await db.execute(
                select(PortalAutomationJob)
                .where(
                    PortalAutomationJob.client_id == client_id,
                    PortalAutomationJob.workflow == "FETCH_FOREIGN_ASSETS",
                )
                .order_by(PortalAutomationJob.created_at.desc())
                .limit(20)
            )
        )
        .scalars()
        .all()
    )
    for job in jobs:
        result = job.result if isinstance(job.result, dict) else {}
        years = result.get("years")
        if not isinstance(years, list):
            continue
        for item in years:
            if not isinstance(item, dict):
                continue
            try:
                year = int(item.get("calendar_year"))
            except (TypeError, ValueError):
                continue
            key = item.get("s3_key")
            if year == calendar_year and isinstance(key, str) and key and key != keep:
                found.append(key)
    unique: list[str] = []
    seen: set[str] = set()
    for key in found:
        if key in seen:
            continue
        seen.add(key)
        unique.append(key)
    return unique


async def drop_replaced_keys(keys: list[str]) -> None:
    bucket = (settings.S3_BUCKET_NAME or "").strip()
    if not bucket:
        return
    for key in keys:
        if ".." in key or not key.startswith("portal-automation/"):
            continue
        try:
            await asyncio.to_thread(_delete_object, bucket, key)
        except Exception:
            logger.warning("Could not delete replaced foreign-assets PDF %s", key)


async def year_row(
    db: AsyncSession, client_id: UUID, calendar_year: int
) -> ClientForeignAssetYear | None:
    return (
        await db.execute(
            select(ClientForeignAssetYear).where(
                ClientForeignAssetYear.client_id == client_id,
                ClientForeignAssetYear.calendar_year == calendar_year,
            )
        )
    ).scalar_one_or_none()


async def delete_foreign_asset_rows(db: AsyncSession, year_id: UUID) -> None:
    await db.execute(
        delete(ClientForeignAssetRow).where(
            ClientForeignAssetRow.foreign_asset_year_id == year_id
        )
    )


async def remember_foreign_asset_year(
    db: AsyncSession,
    *,
    client_id: UUID,
    calendar_year: int,
    status: str,
    job_id: UUID,
    s3_key: str | None = None,
) -> ClientForeignAssetYear | None:
    """Upsert the year the dashboard shows. A failed download does not replace it."""
    if status not in _KEEP_STATUSES:
        return None
    row = await year_row(db, client_id, calendar_year)
    parse_status = PARSE_PENDING if status == "downloaded" else (
        PARSE_NO_DATA if status == "no_data" else None
    )
    if row is None:
        row = ClientForeignAssetYear(
            client_id=client_id,
            calendar_year=calendar_year,
            status=status,
            s3_key=s3_key,
            job_id=job_id,
            fetched_at=_now(),
            parse_status=parse_status,
            parsed_at=None,
        )
        db.add(row)
    else:
        row.status = status
        row.s3_key = s3_key
        row.job_id = job_id
        row.fetched_at = _now()
        row.parse_status = parse_status
        row.parsed_at = None
        if status != "downloaded":
            row.pan = None
            row.assessee_name = None
    await db.flush()
    if row.id is not None:
        await delete_foreign_asset_rows(db, row.id)
    return row


def _parse_iso_date(raw: Any) -> date | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return date.fromisoformat(raw.strip()[:10])
    except ValueError:
        return None


async def portal_date_from_last_fetch(
    db: AsyncSession, client_id: UUID
) -> date | None:
    """My Profile date stored on the latest foreign-assets fetch."""
    jobs = (
        (
            await db.execute(
                select(PortalAutomationJob)
                .where(
                    PortalAutomationJob.client_id == client_id,
                    PortalAutomationJob.workflow == "FETCH_FOREIGN_ASSETS",
                )
                .order_by(PortalAutomationJob.created_at.desc())
                .limit(20)
            )
        )
        .scalars()
        .all()
    )
    for job in jobs:
        result = job.result if isinstance(job.result, dict) else {}
        born = _parse_iso_date(result.get("portal_date_of_birth"))
        if born is not None:
            return born
    return None


async def _mark_parse(
    db: AsyncSession,
    row: ClientForeignAssetYear,
    *,
    status: str,
    parsed: ParsedForeignAssetPdf | None = None,
) -> str:
    row.parse_status = status
    row.parsed_at = _now()
    if parsed is not None:
        if parsed.pan:
            row.pan = parsed.pan
        if parsed.assessee_name:
            row.assessee_name = parsed.assessee_name
        await delete_foreign_asset_rows(db, row.id)
        for item in parsed.rows:
            db.add(
                ClientForeignAssetRow(
                    foreign_asset_year_id=row.id,
                    tsn=item.tsn,
                    country_name=item.country_name,
                    institution_name=item.institution_name,
                    account_number=item.account_number,
                    currency_code=item.currency_code,
                    dividend_fc=item.dividend_fc,
                    interest_fc=item.interest_fc,
                    gross_proceeds_fc=item.gross_proceeds_fc,
                    other_payments_fc=item.other_payments_fc,
                    dividend_inr=item.dividend_inr,
                    interest_inr=item.interest_inr,
                    gross_proceeds_inr=item.gross_proceeds_inr,
                    other_payments_inr=item.other_payments_inr,
                    account_balance_fc=item.account_balance_fc,
                )
            )
    elif status == PARSE_FAILED:
        await delete_foreign_asset_rows(db, row.id)
    await db.flush()
    return status


async def parse_foreign_asset_year(
    db: AsyncSession,
    *,
    client_id: UUID,
    calendar_year: int,
    pan: str | None,
    born_on: date | None,
    pdf_bytes: bytes | None = None,
) -> str:
    """Parse one downloaded year. Never raises. Returns parse_status."""
    row = await year_row(db, client_id, calendar_year)
    if row is None:
        return PARSE_FAILED
    if row.status == "no_data":
        return await _mark_parse(db, row, status=PARSE_NO_DATA)
    if row.status != "downloaded" or not row.s3_key:
        return await _mark_parse(db, row, status=PARSE_FAILED)
    normalized = normalize_pan(pan) or normalize_pan(row.pan)
    if not normalized or born_on is None:
        logger.warning(
            "Foreign-assets parse skipped for %s C.Y. %s: missing PAN or portal date",
            client_id,
            calendar_year,
        )
        return await _mark_parse(db, row, status=PARSE_FAILED)
    try:
        payload = pdf_bytes if pdf_bytes is not None else await download_pdf(row.s3_key)
        parsed = parse_foreign_asset_pdf(
            payload, foreign_assets_password(normalized, born_on)
        )
        return await _mark_parse(db, row, status=PARSE_READY, parsed=parsed)
    except (ForeignAssetParseError, PdfUploadError) as exc:
        logger.warning(
            "Foreign-assets parse failed for %s C.Y. %s: %s",
            client_id,
            calendar_year,
            getattr(exc, "message", exc),
        )
        return await _mark_parse(db, row, status=PARSE_FAILED)
    except Exception:
        logger.exception(
            "Foreign-assets parse crashed for %s C.Y. %s", client_id, calendar_year
        )
        return await _mark_parse(db, row, status=PARSE_FAILED)
