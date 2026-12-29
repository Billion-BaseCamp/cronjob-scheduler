"""DOWNLOAD_FORM67: filed Form 67 PDF stored in S3."""

from __future__ import annotations

from app.portal.workflows.download_form67_job import run_download_form67_job

WORKFLOW = "DOWNLOAD_FORM67"


async def run_download_form67(db, job) -> None:
    await run_download_form67_job(db, job, workflow=WORKFLOW)
