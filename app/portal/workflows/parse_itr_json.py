"""PARSE_ITR_JSON: read stored ITR JSON or XML. No portal login."""

from __future__ import annotations

from app.portal.workflows.parse_itr_json_job import run_parse_itr_json_job

WORKFLOW = "PARSE_ITR_JSON"


async def run_parse_itr_json(db, job) -> None:
    await run_parse_itr_json_job(db, job, workflow=WORKFLOW)
