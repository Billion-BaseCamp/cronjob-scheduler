"""PARSE_FOREIGN_ASSETS: decrypt stored PDFs and replace TSN rows.

No portal login. The PDF password is the client PAN plus the My Profile date
from the last FETCH_FOREIGN_ASSETS job. A parse failure marks that year failed
and still completes the job.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from app.core.config import settings
from app.portal.foreign_asset_status import (
    parse_foreign_asset_year,
    portal_date_from_last_fetch,
)
from app.portal.foreign_assets import calendar_years_from_job, normalize_pan
from app.portal.store import get_client

logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _fail(job, *, error_code: str, message: str) -> None:
    job.status = "failed"
    job.error_code = error_code
    job.error_message = message
    job.worker_id = None
    job.completed_at = _now()


async def run_parse_foreign_assets_job(db, job, *, workflow: str) -> None:
    years = calendar_years_from_job(job)
    if not years:
        job.current_step = "PARSE"
        _fail(
            job,
            error_code="MISSING_CALENDAR_YEARS",
            message="No calendar years were passed for this job.",
        )
        return

    client = await get_client(db, job.client_id)
    if client is None:
        job.current_step = "PARSE"
        _fail(job, error_code="UNKNOWN", message="Client not found")
        return

    job.current_step = "PARSE"
    if settings.PORTAL_AUTOMATION_DRY_RUN:
        job.status = "completed"
        job.error_code = None
        job.error_message = None
        job.worker_id = None
        job.completed_at = _now()
        job.result = {
            "workflow": workflow,
            "dry_run": True,
            "years": [
                {"calendar_year": year, "parse_status": "dry_run"} for year in years
            ],
        }
        return

    pan = normalize_pan(getattr(client, "pan_number", None))
    born_on = await portal_date_from_last_fetch(db, job.client_id)
    saved: list[dict[str, Any]] = []
    for year in years:
        parse_status = await parse_foreign_asset_year(
            db,
            client_id=job.client_id,
            calendar_year=year,
            pan=pan,
            born_on=born_on,
        )
        saved.append({"calendar_year": year, "parse_status": parse_status})

    job.status = "completed"
    job.error_code = None
    job.error_message = None
    job.worker_id = None
    job.completed_at = _now()
    job.result = {"workflow": workflow, "years": saved}
