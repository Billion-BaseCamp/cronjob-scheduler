"""READ_JURISDICTION_DETAILS: My Profile assessing officer, read only."""

from __future__ import annotations

from app.portal.workflows.read_jurisdiction_details_job import (
    run_read_jurisdiction_details,
)

WORKFLOW = "READ_JURISDICTION_DETAILS"


async def run_read_jurisdiction_details_workflow(db, job) -> None:
    await run_read_jurisdiction_details(db, job)
