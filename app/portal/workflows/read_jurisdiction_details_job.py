"""READ_JURISDICTION_DETAILS: login, read My Profile → Jurisdiction Details, logout.

A successful read is stored on ``client_jurisdictions`` for that client.
The job also keeps a copy on ``job.result``. A failed read leaves the
client row as it was.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from app.core.config import settings
from app.portal.actions.login import run_login
from app.portal.actions.login_outcomes import LoginOutcome
from app.portal.actions.logout import run_logout
from app.portal.actions.read_jurisdiction_details import read_jurisdiction_details
from app.portal.evidence import upload_screenshot
from app.portal.evidence_step import EVIDENCE_JURISDICTION, EVIDENCE_LOGIN
from app.portal.jurisdiction_status import remember_client_jurisdiction
from app.portal.store import get_client
from app.portal.workflows.filed_return_status_job import _apply_login_outcome

logger = logging.getLogger(__name__)

WORKFLOW = "READ_JURISDICTION_DETAILS"
STEPS = ("LOGIN", "READ_JURISDICTION", "LOGOUT")
_EVIDENCE_RESULT_KEYS = ("evidence_s3_key", "evidence_step", "login_evidence_s3_key")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _merge_result(job, payload: dict[str, Any]) -> None:
    prior = job.result if isinstance(job.result, dict) else {}
    kept = {key: prior[key] for key in _EVIDENCE_RESULT_KEYS if key in prior}
    job.result = {**payload, **kept}


def _fail(job, *, error_code: str, message: str) -> None:
    job.status = "failed"
    job.error_code = error_code
    job.error_message = message
    job.worker_id = None
    job.waiting_since = None
    job.completed_at = _now()


async def _attach_evidence(job, page: Any, step_name: str) -> None:
    if page is None:
        return
    try:
        png = await page.screenshot(full_page=True)
    except Exception:
        logger.exception("Screenshot failed for %s", step_name)
        return
    try:
        key = await upload_screenshot(job.id, step_name, png)
    except Exception:
        logger.exception("Evidence upload failed for %s", step_name)
        return
    if not key:
        return
    job.result = {
        **(job.result or {}),
        "evidence_s3_key": key,
        "evidence_step": step_name,
    }


async def run_read_jurisdiction_details(db, job) -> None:
    client = await get_client(db, job.client_id)
    if client is None:
        job.current_step = STEPS[0]
        _fail(job, error_code="UNKNOWN", message="Client not found")
        return

    page = None
    browser = None
    playwright = None
    try:
        try:
            if not settings.PORTAL_AUTOMATION_DRY_RUN:
                from playwright.async_api import async_playwright

                from app.portal.browser import launch_portal_page

                playwright = await async_playwright().start()
                browser, page = await launch_portal_page(playwright)

            outcome = await run_login(client, page)
            job.current_step = STEPS[0]
            if outcome != LoginOutcome.SUCCESS:
                if outcome != LoginOutcome.MISSING_PASSWORD:
                    await _attach_evidence(job, page, EVIDENCE_LOGIN)
            if not _apply_login_outcome(job, client, outcome):
                return

            job.current_step = STEPS[1]
            details = await read_jurisdiction_details(page)
            await _attach_evidence(job, page, EVIDENCE_JURISDICTION)
            if details.error_code:
                await run_logout(page)
                _fail(
                    job,
                    error_code=details.error_code,
                    message=details.message or "Could not read Jurisdiction Details.",
                )
                return

            job.current_step = STEPS[2]
            logged_out = await run_logout(page)
            job.status = "completed"
            job.error_code = None
            job.error_message = None
            job.worker_id = None
            job.completed_at = _now()
            payload: dict[str, Any] = {
                "workflow": WORKFLOW,
                "login_ok": True,
                "logged_out": logged_out,
                **details.as_result(),
            }
            if settings.PORTAL_AUTOMATION_DRY_RUN:
                payload["dry_run"] = True
            _merge_result(job, payload)
            if db is not None and not settings.PORTAL_AUTOMATION_DRY_RUN:
                await remember_client_jurisdiction(
                    db,
                    client_id=job.client_id,
                    job_id=job.id,
                    details=details.as_result(),
                )
        except Exception:
            logger.exception("%s crashed for job %s", WORKFLOW, job.id)
            step = job.current_step or EVIDENCE_LOGIN
            await _attach_evidence(
                job,
                page,
                EVIDENCE_JURISDICTION if step == STEPS[1] else EVIDENCE_LOGIN,
            )
            _fail(
                job,
                error_code="UNKNOWN",
                message="Worker crashed while processing this job.",
            )
    finally:
        if browser is not None:
            await browser.close()
        if playwright is not None:
            await playwright.stop()
