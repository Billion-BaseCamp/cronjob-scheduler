"""Store one parsed filed ITR year. A failed parse keeps the downloaded file."""

from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from nucleus.models.itr_filed import (
    ITRFiledAdvanceTax,
    ITRFiledALAsset,
    ITRFiledBPSummary,
    ITRFiledCGBucket,
    ITRFiledDeduction,
    ITRFiledEIExempt,
    ITRFiledESOP,
    ITRFiledFABankAccount,
    ITRFiledFACashValueInsurance,
    ITRFiledFACustodialAccount,
    ITRFiledFAEquityDebt,
    ITRFiledFAFinancialInterest,
    ITRFiledFAForeignTrust,
    ITRFiledFAImmovableProperty,
    ITRFiledFAOtherAsset,
    ITRFiledFAOtherForeignIncome,
    ITRFiledFASigningAuthority,
    ITRFiledFSICountry,
    ITRFiledHeadline,
    ITRFiledHPProperty,
    ITRFiledLossSetoff,
    ITRFiledOSDividend,
    ITRFiledOSDtaa,
    ITRFiledOSInterest,
    ITRFiledOSOtherLine,
    ITRFiledSalaryEmployer,
    ITRFiledSISpecialRate,
    ITRFiledSPI,
    ITRFiledTaxDeducted,
    ITRFiledTRCountry,
    ITRFiledYearSummary,
)
from nucleus.models.portal_automation import ClientItrJsonYear
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.portal.evidence import PdfUploadError, download_pdf
from app.portal.itr_filed_parse import FiledItrParseError, ParsedFiledItr, parse_filed_itr_bytes
from app.portal.itr_json import itr_file_format

logger = logging.getLogger(__name__)

PARSE_PENDING = "pending"
PARSE_READY = "ready"
PARSE_FAILED = "failed"
PARSE_NO_DATA = "no_data"

_FACT_MODELS = (
    ITRFiledHeadline,
    ITRFiledSalaryEmployer,
    ITRFiledHPProperty,
    ITRFiledOSInterest,
    ITRFiledOSDividend,
    ITRFiledOSOtherLine,
    ITRFiledOSDtaa,
    ITRFiledCGBucket,
    ITRFiledBPSummary,
    ITRFiledFSICountry,
    ITRFiledTRCountry,
    ITRFiledFABankAccount,
    ITRFiledFACustodialAccount,
    ITRFiledFAEquityDebt,
    ITRFiledFACashValueInsurance,
    ITRFiledFAFinancialInterest,
    ITRFiledFAImmovableProperty,
    ITRFiledFAOtherAsset,
    ITRFiledFASigningAuthority,
    ITRFiledFAForeignTrust,
    ITRFiledFAOtherForeignIncome,
    ITRFiledTaxDeducted,
    ITRFiledAdvanceTax,
    ITRFiledDeduction,
    ITRFiledEIExempt,
    ITRFiledALAsset,
    ITRFiledLossSetoff,
    ITRFiledSISpecialRate,
    ITRFiledESOP,
    ITRFiledSPI,
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def year_row(
    db: AsyncSession, client_id: UUID, assessment_year: str
) -> ClientItrJsonYear | None:
    return (
        await db.execute(
            select(ClientItrJsonYear).where(
                ClientItrJsonYear.client_id == client_id,
                ClientItrJsonYear.assessment_year == assessment_year,
            )
        )
    ).scalar_one_or_none()


async def _delete_facts(db: AsyncSession, summary_id: UUID) -> None:
    for model in _FACT_MODELS:
        await db.execute(
            delete(model).where(model.filed_year_summary_id == summary_id)
        )


async def _summary_row(
    db: AsyncSession, client_id: UUID, assessment_year: str
) -> ITRFiledYearSummary | None:
    return (
        await db.execute(
            select(ITRFiledYearSummary).where(
                ITRFiledYearSummary.client_id == client_id,
                ITRFiledYearSummary.assessment_year == assessment_year,
            )
        )
    ).scalar_one_or_none()


def _add(db: AsyncSession, model, summary_id: UUID, values: dict[str, Any]) -> None:
    db.add(model(filed_year_summary_id=summary_id, **values))


async def _store_parsed(
    db: AsyncSession,
    *,
    client_id: UUID,
    year: ClientItrJsonYear,
    raw: bytes,
    parsed: ParsedFiledItr,
) -> None:
    summary = await _summary_row(db, client_id, year.assessment_year)
    filename = "itr.xml" if parsed.file_format == "xml" else "itr.json"
    digest = hashlib.sha256(raw).hexdigest()
    keep_dashboard_file = (
        summary is not None
        and summary.s3_key
        and not summary.s3_key.startswith("portal-automation/")
    )
    if summary is None:
        summary = ITRFiledYearSummary(
            client_id=client_id,
            assessment_year=parsed.assessment_year,
            financial_year=parsed.financial_year,
            s3_key=year.s3_key or "",
            original_filename=filename,
        )
        db.add(summary)
        await db.flush()
    summary.financial_year = parsed.financial_year
    summary.pan = parsed.pan
    summary.itr_type = parsed.itr_type
    summary.file_size_bytes = len(raw)
    summary.content_sha256 = digest
    summary.source = summary.source or "portal"
    summary.file_format = parsed.file_format
    summary.status = "ready"
    summary.total_income = parsed.total_income
    summary.tax_payable = parsed.tax_payable
    summary.refund_due = parsed.refund_due
    if not keep_dashboard_file:
        summary.s3_key = year.s3_key or summary.s3_key
        summary.original_filename = filename
        summary.source = "portal"
    await _delete_facts(db, summary.id)
    headline = dict(parsed.headline)
    _add(db, ITRFiledHeadline, summary.id, headline)
    for row in parsed.salary:
        _add(db, ITRFiledSalaryEmployer, summary.id, row)
    for row in parsed.hp:
        _add(db, ITRFiledHPProperty, summary.id, row)
    for row in parsed.os_interest:
        _add(db, ITRFiledOSInterest, summary.id, row)
    for row in parsed.os_dividends:
        _add(db, ITRFiledOSDividend, summary.id, row)
    for row in parsed.os_other:
        _add(db, ITRFiledOSOtherLine, summary.id, row)
    for row in parsed.os_dtaa:
        _add(db, ITRFiledOSDtaa, summary.id, row)
    for row in parsed.cg:
        _add(db, ITRFiledCGBucket, summary.id, row)
    if parsed.bp is not None:
        _add(db, ITRFiledBPSummary, summary.id, parsed.bp)
    for row in parsed.fsi:
        _add(db, ITRFiledFSICountry, summary.id, row)
    for row in parsed.tr:
        _add(db, ITRFiledTRCountry, summary.id, row)
    for row in parsed.fa_bank:
        _add(db, ITRFiledFABankAccount, summary.id, row)
    for row in parsed.fa_custodial:
        _add(db, ITRFiledFACustodialAccount, summary.id, row)
    for row in parsed.fa_equity:
        _add(db, ITRFiledFAEquityDebt, summary.id, row)
    for row in parsed.fa_insurance:
        _add(db, ITRFiledFACashValueInsurance, summary.id, row)
    for row in parsed.fa_interest:
        _add(db, ITRFiledFAFinancialInterest, summary.id, row)
    for row in parsed.fa_immovable:
        _add(db, ITRFiledFAImmovableProperty, summary.id, row)
    for row in parsed.fa_other:
        _add(db, ITRFiledFAOtherAsset, summary.id, row)
    for row in parsed.fa_signing:
        _add(db, ITRFiledFASigningAuthority, summary.id, row)
    for row in parsed.fa_trust:
        _add(db, ITRFiledFAForeignTrust, summary.id, row)
    for row in parsed.fa_income:
        _add(db, ITRFiledFAOtherForeignIncome, summary.id, row)
    for row in parsed.tds:
        _add(db, ITRFiledTaxDeducted, summary.id, row)
    for row in parsed.advance_tax:
        _add(db, ITRFiledAdvanceTax, summary.id, row)
    for row in parsed.deductions:
        _add(db, ITRFiledDeduction, summary.id, row)
    for row in parsed.ei:
        _add(db, ITRFiledEIExempt, summary.id, row)
    for row in parsed.al:
        _add(db, ITRFiledALAsset, summary.id, row)
    for row in parsed.losses:
        _add(db, ITRFiledLossSetoff, summary.id, row)
    for row in parsed.si:
        _add(db, ITRFiledSISpecialRate, summary.id, row)
    for row in parsed.esop:
        _add(db, ITRFiledESOP, summary.id, row)
    for row in parsed.spi:
        _add(db, ITRFiledSPI, summary.id, row)
    await db.flush()


async def parse_filed_itr_year(
    db: AsyncSession,
    *,
    client_id: UUID,
    assessment_year: str,
    payload: bytes | None = None,
) -> str:
    """Parse one downloaded year. Never raises. Returns parse_status."""
    row = await year_row(db, client_id, assessment_year)
    if row is None:
        return PARSE_FAILED
    if row.status == "no_filing":
        row.parse_status = PARSE_NO_DATA
        row.parsed_at = _now()
        await db.flush()
        return PARSE_NO_DATA
    if row.status != "downloaded" or not row.s3_key:
        row.parse_status = PARSE_FAILED
        row.parsed_at = _now()
        await db.flush()
        return PARSE_FAILED
    try:
        raw = payload if payload is not None else await download_pdf(row.s3_key)
        parsed = parse_filed_itr_bytes(
            raw,
            assessment_year=assessment_year,
            file_format=itr_file_format(assessment_year),
        )
        async with db.begin_nested():
            await _store_parsed(
                db, client_id=client_id, year=row, raw=raw, parsed=parsed
            )
        row.parse_status = PARSE_READY
        row.parsed_at = _now()
        await db.flush()
        return PARSE_READY
    except (FiledItrParseError, PdfUploadError) as exc:
        logger.warning(
            "ITR parse failed for %s AY %s: %s",
            client_id,
            assessment_year,
            getattr(exc, "message", exc),
        )
        row.parse_status = PARSE_FAILED
        row.parsed_at = _now()
        await db.flush()
        return PARSE_FAILED
    except Exception:
        logger.exception("ITR parse crashed for %s AY %s", client_id, assessment_year)
        row.parse_status = PARSE_FAILED
        row.parsed_at = _now()
        await db.flush()
        return PARSE_FAILED
