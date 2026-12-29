"""DOWNLOAD_FORM67: login once, download each selected Form 67 PDF, log out.

The year list is ``result.assessment_years``. A job with only
``assessment_year`` downloads that one year. Each year is stored at
``portal-automation/form67/{client_id}/{assessment_year}/form67.pdf``.
A later run for the same client and year overwrites that object.
``form67_filed`` is not changed. A year with no filing is recorded and the
job continues. A stuck page stops the run.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from app.core.config import settings
from app.portal.actions.download_form67 import (
    FORM67_NOT_FILED,
    Form67PdfScrape,
    download_form67_pdf,
    no_filing_message,
)
from app.portal.actions.login import run_login
from app.portal.actions.login_outcomes import LoginOutcome
from app.portal.actions.logout import run_logout
from app.portal.actions.read_form67_status import YEAR_LIST_SELECTOR
from app.portal.actions.view_filed_forms import run_open_form67_year_list
from app.portal.evidence import Form67PdfUploadError, upload_form67_pdf, upload_screenshot
from app.portal.evidence_step import EVIDENCE_FILED_FORMS, EVIDENCE_LOGIN
from app.portal.form67_pdf import form67_pdf_filename, form67_years_from_job
from app.portal.page_open import DRIFT, PageAttempts, PageOpen, classify_form67_download
from app.portal.store import get_client
from app.portal.workflows.filed_return_status_job import _apply_login_outcome

logger = logging.getLogger(__name__)

STEPS = ("LOGIN", "VIEW_FILED_FORMS", "DOWNLOAD_FORM", "LOGOUT")
_EVIDENCE_RESULT_KEYS = ("evidence_s3_key", "evidence_step", "login_evidence_s3_key")
_OPEN_FAILED = (
    "Could not open e-File → Income Tax Forms → View Filed Forms → Form 67."
)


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
    job.completed_at = _now()


def _complete(
    job, *, error_code: str | None = None, message: str | None = None
) -> None:
    job.status = "completed"
    job.error_code = error_code
    job.error_message = message
    job.worker_id = None
    job.completed_at = _now()


async def _maybe_screenshot(page: Any, job_id, step_name: str) -> str | None:
    if page is None:
        return None
    try:
        png = await page.screenshot(full_page=True)
    except Exception:
        logger.exception("Screenshot failed for %s", step_name)
        return None
    try:
        return await upload_screenshot(job_id, step_name, png)
    except Exception:
        logger.exception("Evidence upload failed for %s", step_name)
        return None


async def _attach_evidence(job, page: Any, step_name: str) -> None:
    key = await _maybe_screenshot(page, job.id, step_name)
    if not key:
        return
    job.result = {
        **(job.result or {}),
        "evidence_s3_key": key,
        "evidence_step": step_name,
    }


def _year_result(
    workflow: str,
    *,
    assessment_year: str,
    status: str,
    logged_out: bool,
    opened_filed_forms: bool = False,
    scrape: Form67PdfScrape | None = None,
    s3_key: str | None = None,
    file_size_bytes: int | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "workflow": workflow,
        "assessment_year": assessment_year,
        "status": status,
        "year_status": status,
        "login_ok": True,
        "opened_filed_forms": opened_filed_forms,
        "logged_out": logged_out,
        "filing_date": scrape.filing_date if scrape is not None else None,
        "filing_type": scrape.filing_type if scrape is not None else None,
        "acknowledgement_no": scrape.acknowledgement_no if scrape is not None else None,
        "form67_status": scrape.form67_status if scrape is not None else None,
        "filed_by": scrape.filed_by if scrape is not None else None,
        "form67_pdf_s3_key": s3_key,
        "file_name": form67_pdf_filename(assessment_year) if s3_key else None,
        "file_size_bytes": file_size_bytes,
    }
    if scrape is not None and scrape.error_code:
        payload["error_code"] = scrape.error_code
    if scrape is not None and scrape.error_message:
        payload["error_message"] = scrape.error_message
    if dry_run:
        payload["dry_run"] = True
    return payload


def _bundle(
    workflow: str,
    *,
    years: list[str],
    entries: list[dict[str, Any]],
    logged_out: bool,
    dry_run: bool = False,
) -> dict[str, Any]:
    """One year keeps the existing result fields. Several years are listed on ``years``."""
    downloaded = [item for item in entries if item.get("year_status") == "downloaded"]
    if downloaded:
        status = "downloaded"
    elif entries and all(item.get("year_status") == "no_filing" for item in entries):
        status = "no_filing"
    elif dry_run:
        status = "dry_run"
    else:
        status = "failed"
    head = (
        entries[0]
        if len(entries) == 1
        else {
            "workflow": workflow,
            "assessment_year": years[0] if years else None,
            "status": status,
            "login_ok": True,
            "opened_filed_forms": True,
            "logged_out": logged_out,
            "form67_pdf_s3_key": (
                downloaded[0].get("form67_pdf_s3_key") if downloaded else None
            ),
            "file_name": downloaded[0].get("file_name") if downloaded else None,
        }
    )
    payload = {
        **head,
        "status": head.get("status") if len(entries) == 1 else status,
        "assessment_years": years,
        "years": entries,
        "logged_out": logged_out,
    }
    if dry_run:
        payload["dry_run"] = True
    return payload


async def _year_list_visible(page: Any) -> bool:
    if page is None:
        return False
    try:
        return await page.locator(YEAR_LIST_SELECTOR).first.is_visible()
    except Exception:
        return False


async def _store_year(job, scrape: Form67PdfScrape) -> tuple[Form67PdfScrape, str | None]:
    if scrape.status != "downloaded" or scrape.payload is None:
        return scrape, None
    try:
        key = await upload_form67_pdf(
            job.client_id, scrape.assessment_year, scrape.payload
        )
        return scrape, key
    except Form67PdfUploadError as exc:
        return (
            Form67PdfScrape(
                assessment_year=scrape.assessment_year,
                status="failed",
                filing_date=scrape.filing_date,
                filing_type=scrape.filing_type,
                acknowledgement_no=scrape.acknowledgement_no,
                form67_status=scrape.form67_status,
                filed_by=scrape.filed_by,
                error_code="S3_UPLOAD_FAILED",
                error_message=exc.message,
            ),
            None,
        )


async def run_download_form67_job(db, job, *, workflow: str) -> None:
    try:
        years = form67_years_from_job(job)
    except ValueError:
        job.current_step = STEPS[0]
        _fail(
            job,
            error_code="MISSING_ASSESSMENT_YEAR",
            message="A valid assessment year (e.g. 2026-27) is required.",
        )
        return
    if not years:
        job.current_step = STEPS[0]
        _fail(
            job,
            error_code="MISSING_ASSESSMENT_YEAR",
            message="A valid assessment year (e.g. 2026-27) is required.",
        )
        return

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

            if settings.PORTAL_AUTOMATION_DRY_RUN:
                job.current_step = STEPS[3]
                logged_out = await run_logout(page)
                _complete(job)
                _merge_result(
                    job,
                    _bundle(
                        workflow,
                        years=years,
                        entries=[
                            _year_result(
                                workflow,
                                assessment_year=year,
                                status="dry_run",
                                logged_out=logged_out,
                                dry_run=True,
                            )
                            for year in years
                        ],
                        logged_out=logged_out,
                        dry_run=True,
                    ),
                )
                return

            job.current_step = STEPS[1]
            attempts = PageAttempts(page)

            async def _open_list(_reopened: bool) -> PageOpen:
                opened = await run_open_form67_year_list(page)
                if opened == "not_filed":
                    return PageOpen(kind="empty", empty_visible=True, value="not_filed")
                if opened == "opened":
                    return PageOpen(kind="data", value="opened")
                return PageOpen(kind="unsettled")

            listed = await attempts.read(_open_list)
            if listed.kind == DRIFT:
                await _attach_evidence(job, page, EVIDENCE_FILED_FORMS)
                await run_logout(page)
                _fail(job, error_code="UI_DRIFT", message=_OPEN_FAILED)
                return

            no_form67 = listed.value == "not_filed" or listed.kind == "empty"
            job.current_step = STEPS[2]
            entries: list[dict[str, Any]] = []
            failure: tuple[str, str] | None = None

            if no_form67:
                for year in years:
                    scrape = Form67PdfScrape(
                        assessment_year=year,
                        status="no_filing",
                        error_code=FORM67_NOT_FILED,
                        error_message=no_filing_message(year),
                    )
                    entries.append(
                        _year_result(
                            workflow,
                            assessment_year=year,
                            status="no_filing",
                            logged_out=False,
                            scrape=scrape,
                        )
                    )
            else:
                for year in years:

                    async def _download_year(
                        _reopened: bool, year: str = year
                    ) -> PageOpen:
                        if _reopened or not await _year_list_visible(page):
                            opened_now = await run_open_form67_year_list(page)
                            if opened_now == "not_filed":
                                scrape = Form67PdfScrape(
                                    assessment_year=year,
                                    status="no_filing",
                                    error_code=FORM67_NOT_FILED,
                                    error_message=no_filing_message(year),
                                )
                                return PageOpen(
                                    kind="empty", empty_visible=True, value=scrape
                                )
                            if opened_now != "opened":
                                scrape = Form67PdfScrape(
                                    assessment_year=year,
                                    status="failed",
                                    error_code="UI_DRIFT",
                                    error_message=_OPEN_FAILED,
                                )
                                return PageOpen(kind="unsettled", value=scrape)
                        scrape = await download_form67_pdf(page, year)
                        kind = classify_form67_download(
                            scrape.status, scrape.error_code
                        )
                        return PageOpen(
                            kind=kind,
                            empty_visible=kind == "empty",
                            value=scrape,
                        )

                    downloaded = await attempts.read(_download_year)
                    scrape = downloaded.value
                    if downloaded.kind == DRIFT or not isinstance(
                        scrape, Form67PdfScrape
                    ):
                        message = (
                            scrape.error_message
                            if isinstance(scrape, Form67PdfScrape)
                            and scrape.error_message
                            else _OPEN_FAILED
                        )
                        failure = ("UI_DRIFT", message)
                        entries.append(
                            _year_result(
                                workflow,
                                assessment_year=year,
                                status="failed",
                                logged_out=False,
                                scrape=(
                                    scrape
                                    if isinstance(scrape, Form67PdfScrape)
                                    else None
                                ),
                            )
                        )
                        break

                    scrape, s3_key = await _store_year(job, scrape)
                    entry = _year_result(
                        workflow,
                        assessment_year=scrape.assessment_year,
                        status=scrape.status,
                        logged_out=False,
                        opened_filed_forms=True,
                        scrape=scrape,
                        s3_key=s3_key,
                        file_size_bytes=(
                            len(scrape.payload)
                            if scrape.payload is not None and s3_key
                            else None
                        ),
                    )
                    if scrape.status not in {"downloaded", "no_filing"}:
                        if failure is None:
                            failure = (
                                scrape.error_code or "DOWNLOAD_FAILED",
                                scrape.error_message
                                or "Form 67 PDF download failed.",
                            )
                    entries.append(entry)
                    if scrape.error_code == "UI_DRIFT":
                        break

                seen = {
                    str(item.get("assessment_year") or "")
                    for item in entries
                }
                for year in years:
                    if year in seen:
                        continue
                    entries.append(
                        _year_result(
                            workflow,
                            assessment_year=year,
                            status="skipped",
                            logged_out=False,
                        )
                    )

            await _attach_evidence(job, page, EVIDENCE_FILED_FORMS)
            job.current_step = STEPS[3]
            logged_out = await run_logout(page)
            payload = _bundle(
                workflow,
                years=years,
                entries=entries,
                logged_out=logged_out,
            )
            if failure is not None:
                _fail(job, error_code=failure[0], message=failure[1])
            elif entries and all(
                item.get("year_status") == "no_filing" for item in entries
            ):
                _complete(
                    job,
                    error_code=FORM67_NOT_FILED,
                    message=entries[0].get("error_message")
                    or no_filing_message(years[0]),
                )
            else:
                _complete(job)
            _merge_result(job, payload)
        except Exception:
            logger.exception("%s crashed for job %s", workflow, job.id)
            await _attach_evidence(job, page, EVIDENCE_LOGIN)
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
