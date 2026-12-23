"""PARSE_ITR_JSON: read stored ITR JSON/XML files. No portal login.

A parse failure marks that year failed and still completes the job.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from app.core.config import settings
from app.portal.itr_filed_status import parse_filed_itr_year
from app.portal.itr_json import assessment_years_from_job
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


async def run_parse_itr_json_job(db, job, *, workflow: str) -> None:
    years = assessment_years_from_job(job)
    if not years:
        job.current_step = "PARSE"
        _fail(
            job,
            error_code="MISSING_ASSESSMENT_YEARS",
            message="No assessment years were passed for this job.",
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
                {"assessment_year": year, "parse_status": "dry_run"} for year in years
            ],
        }
        return

    saved: list[dict[str, Any]] = []
    for year in years:
        parse_status = await parse_filed_itr_year(
            db, client_id=job.client_id, assessment_year=year
        )
        saved.append({"assessment_year": year, "parse_status": parse_status})

    job.status = "completed"
    job.error_code = None
    job.error_message = None
    job.worker_id = None
    job.completed_at = _now()
    job.result = {"workflow": workflow, "assessment_years": years, "years": saved}
