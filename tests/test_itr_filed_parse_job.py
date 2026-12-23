"""Parse after download must not fail the ITR download job."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from app.portal.workflows.parse_itr_json_job import run_parse_itr_json_job


def test_parse_job_completes_when_a_year_fails(monkeypatch) -> None:
    client = SimpleNamespace(id=uuid4())
    job = SimpleNamespace(
        id=uuid4(),
        client_id=client.id,
        assessment_year="2026-27",
        result={"assessment_years": ["2026-27", "2021-22"]},
        current_step=None,
        status="running",
        error_code=None,
        error_message=None,
        worker_id="worker",
        completed_at=None,
    )
    monkeypatch.setattr(
        "app.portal.workflows.parse_itr_json_job.settings.PORTAL_AUTOMATION_DRY_RUN",
        False,
    )
    monkeypatch.setattr(
        "app.portal.workflows.parse_itr_json_job.get_client",
        AsyncMock(return_value=client),
    )
    monkeypatch.setattr(
        "app.portal.workflows.parse_itr_json_job.parse_filed_itr_year",
        AsyncMock(side_effect=["failed", "ready"]),
    )

    asyncio.run(run_parse_itr_json_job(None, job, workflow="PARSE_ITR_JSON"))
    assert job.status == "completed"
    assert job.result["years"] == [
        {"assessment_year": "2026-27", "parse_status": "failed"},
        {"assessment_year": "2021-22", "parse_status": "ready"},
    ]


def test_parse_job_missing_years_fails() -> None:
    job = SimpleNamespace(
        id=uuid4(),
        client_id=uuid4(),
        assessment_year="",
        result={},
        current_step=None,
        status="running",
        error_code=None,
        error_message=None,
        worker_id="worker",
        completed_at=None,
    )
    asyncio.run(run_parse_itr_json_job(None, job, workflow="PARSE_ITR_JSON"))
    assert job.status == "failed"
    assert job.error_code == "MISSING_ASSESSMENT_YEARS"
