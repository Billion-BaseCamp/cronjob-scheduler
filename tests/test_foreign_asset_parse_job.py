"""Parse after download must not fail the fetch job."""

from __future__ import annotations

import asyncio
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from app.portal.workflows.parse_foreign_assets_job import run_parse_foreign_assets_job


def test_parse_job_completes_when_a_year_fails(monkeypatch) -> None:
    client = SimpleNamespace(id=uuid4(), pan_number="AAAAA1234A")
    job = SimpleNamespace(
        id=uuid4(),
        client_id=client.id,
        params={"calendar_years": [2024, 2025]},
        result=None,
        current_step=None,
        status="running",
        error_code=None,
        error_message=None,
        worker_id="worker",
        completed_at=None,
    )
    monkeypatch.setattr(
        "app.portal.workflows.parse_foreign_assets_job.settings.PORTAL_AUTOMATION_DRY_RUN",
        False,
    )
    monkeypatch.setattr(
        "app.portal.workflows.parse_foreign_assets_job.get_client",
        AsyncMock(return_value=client),
    )
    monkeypatch.setattr(
        "app.portal.workflows.parse_foreign_assets_job.portal_date_from_last_fetch",
        AsyncMock(return_value=date(1991, 1, 21)),
    )
    monkeypatch.setattr(
        "app.portal.workflows.parse_foreign_assets_job.parse_foreign_asset_year",
        AsyncMock(side_effect=["failed", "ready"]),
    )

    asyncio.run(
        run_parse_foreign_assets_job(None, job, workflow="PARSE_FOREIGN_ASSETS")
    )
    assert job.status == "completed"
    assert job.result["years"] == [
        {"calendar_year": 2024, "parse_status": "failed"},
        {"calendar_year": 2025, "parse_status": "ready"},
    ]


def test_parse_job_missing_years_fails() -> None:
    job = SimpleNamespace(
        id=uuid4(),
        client_id=uuid4(),
        params={},
        result=None,
        current_step=None,
        status="running",
        error_code=None,
        error_message=None,
        worker_id="worker",
        completed_at=None,
    )
    asyncio.run(
        run_parse_foreign_assets_job(None, job, workflow="PARSE_FOREIGN_ASSETS")
    )
    assert job.status == "failed"
    assert job.error_code == "MISSING_CALENDAR_YEARS"
