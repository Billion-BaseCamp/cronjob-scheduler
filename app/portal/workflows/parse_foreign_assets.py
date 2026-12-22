"""PARSE_FOREIGN_ASSETS: read stored FAI PDFs. No portal login."""

from __future__ import annotations

from app.portal.workflows.parse_foreign_assets_job import run_parse_foreign_assets_job

WORKFLOW = "PARSE_FOREIGN_ASSETS"


async def run_parse_foreign_assets(db, job) -> None:
    await run_parse_foreign_assets_job(db, job, workflow=WORKFLOW)
