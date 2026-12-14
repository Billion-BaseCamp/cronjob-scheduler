"""Jurisdiction Details parse and dry-run job."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

pytest.importorskip("playwright")
pytest.importorskip("nucleus")

from app.portal.actions.login_outcomes import LoginOutcome
from app.portal.actions.read_jurisdiction_details import (
    jurisdiction_answered,
    parse_jurisdiction_text,
)
from app.portal.workflows.read_jurisdiction_details_job import (
    run_read_jurisdiction_details,
)

_PAGE = """
Jurisdiction Details
Area Code KAR
AO Type W
AO Number 96
Range Code 313
Jurisdiction WARD 5(3)(4), BANGALORE/
Email Id BANGALORE.ITO5.3.4@INCOME TAX.GOV.IN
Building Name HMT BUILDING, BANGALORE
"""


def test_parse_reads_the_assessing_officer() -> None:
    details = parse_jurisdiction_text(_PAGE)
    assert details.area_code == "KAR"
    assert details.ao_type == "W"
    assert details.ao_number == "96"
    assert details.range_code == "313"
    assert details.jurisdiction == "WARD 5(3)(4), BANGALORE/"
    assert details.email_id == "BANGALORE.ITO5.3.4@INCOMETAX.GOV.IN"
    assert details.building_name == "HMT BUILDING, BANGALORE"
    assert jurisdiction_answered(details)


def test_blank_page_is_not_an_answer() -> None:
    details = parse_jurisdiction_text("Jurisdiction Details Loading")
    assert not jurisdiction_answered(details)


def test_label_text_is_not_an_assessing_officer() -> None:
    details = parse_jurisdiction_text(
        "Area Code AO Type AO Number Range Code Jurisdiction Email Id Building Name"
    )
    assert details.area_code == "AO Type"
    assert not jurisdiction_answered(details)


def _job():
    return SimpleNamespace(
        id=uuid4(),
        client_id=uuid4(),
        status="running",
        current_step=None,
        error_code="OLD",
        error_message="old",
        worker_id="worker",
        result=None,
        waiting_since=None,
        completed_at=None,
        attempt=1,
    )


async def test_dry_run_completes_without_a_browser(monkeypatch) -> None:
    job = _job()
    client = SimpleNamespace(id=job.client_id, it_portal_pass="encrypted")

    async def get_client(db, client_id):
        return client

    async def run_login(found, page):
        assert page is None
        return LoginOutcome.SUCCESS

    async def run_logout(page):
        return True

    monkeypatch.setattr(
        "app.portal.workflows.read_jurisdiction_details_job.settings.PORTAL_AUTOMATION_DRY_RUN",
        True,
    )
    monkeypatch.setattr(
        "app.portal.workflows.read_jurisdiction_details_job.get_client", get_client
    )
    monkeypatch.setattr(
        "app.portal.workflows.read_jurisdiction_details_job.run_login", run_login
    )
    monkeypatch.setattr(
        "app.portal.workflows.read_jurisdiction_details_job.run_logout", run_logout
    )

    await run_read_jurisdiction_details(None, job)

    assert job.status == "completed"
    assert job.current_step == "LOGOUT"
    assert job.result["workflow"] == "READ_JURISDICTION_DETAILS"
    assert job.result["dry_run"] is True
    assert job.result["login_ok"] is True
