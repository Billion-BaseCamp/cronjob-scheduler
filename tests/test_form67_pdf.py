"""Form 67 PDF helpers, download labels, and the dry-run job."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from app.portal.actions.download_form67 import card_download_fields, no_filing_message
from app.portal.form67_pdf import (
    form67_pdf_filename,
    form67_pdf_s3_key,
    form67_years_from_job,
    is_form67_pdf,
    normalize_form67_assessment_year,
)
from app.portal.page_open import DATA, EMPTY, FATAL, UNSETTLED, classify_form67_download

_CARD = """
A.Y. 2026-27
Filing Date
18-Dec-2026
Form submitted
18-Dec-2026
Filing Type
Original
Status
Successfully e-Verified
Acknowledgement No :
647263250181226
Filed By :
SELF
Download Form
Download Receipt
Download Attachments
"""


def test_form67_pdf_key_and_filename() -> None:
    client_id = uuid4()
    assert normalize_form67_assessment_year("2026-27") == "2026-27"
    assert (
        form67_pdf_s3_key(client_id, "2026-27")
        == f"portal-automation/form67/{client_id}/2026-27/form67.pdf"
    )
    assert form67_pdf_filename("2026-27") == "Form67_2026-27.pdf"
    assert is_form67_pdf(b"%PDF-1.4 form")
    assert not is_form67_pdf(b"not a pdf")
    assert not is_form67_pdf(b"")


def test_form67_years_from_job_prefers_queued_list() -> None:
    job = SimpleNamespace(
        assessment_year="2026-27",
        result={"assessment_years": ["2025-26", "2026-27", "2025-26", "bad"]},
    )
    assert form67_years_from_job(job) == ["2025-26", "2026-27"]
    single = SimpleNamespace(assessment_year="2026-27", result=None)
    assert form67_years_from_job(single) == ["2026-27"]


def test_form67_pdf_year_rejects_bad_labels() -> None:
    for raw in ("", "2026", "2026-28", "../2026-27"):
        try:
            normalize_form67_assessment_year(raw)
        except ValueError:
            continue
        raise AssertionError(f"accepted {raw!r}")


def test_card_download_fields_from_year_list() -> None:
    fields = card_download_fields(_CARD)
    assert fields["filing_date"] == "18-Dec-2026"
    assert fields["filing_type"] == "Original"
    assert fields["acknowledgement_no"] == "647263250181226"
    assert fields["form67_status"] == "Successfully e-Verified"
    assert fields["filed_by"] == "SELF"
    assert "No Form 67 filing" in no_filing_message("2026-27")


def test_classify_form67_download() -> None:
    assert classify_form67_download("downloaded", None) == DATA
    assert classify_form67_download("no_filing", "FORM67_NOT_FILED") == EMPTY
    assert classify_form67_download("failed", "UI_DRIFT") == UNSETTLED
    assert classify_form67_download("failed", "DOWNLOAD_FAILED") == FATAL


def test_download_form67_registered() -> None:
    from app.portal.workflows.registry import get_runner

    assert get_runner("DOWNLOAD_FORM67") is not None


def test_download_form67_job_requires_valid_year() -> None:
    from app.portal.workflows import download_form67_job as job_mod

    job = SimpleNamespace(
        id=uuid4(),
        client_id=uuid4(),
        assessment_year="bad-year",
        result=None,
        current_step=None,
        status="running",
        error_code=None,
        error_message=None,
        worker_id="worker",
        completed_at=None,
    )
    asyncio.run(job_mod.run_download_form67_job(None, job, workflow="DOWNLOAD_FORM67"))
    assert job.status == "failed"
    assert job.error_code == "MISSING_ASSESSMENT_YEAR"


def test_download_form67_job_dry_run_completes(monkeypatch) -> None:
    from app.portal.actions.login_outcomes import LoginOutcome
    from app.portal.workflows import download_form67_job as job_mod

    client = SimpleNamespace(id=uuid4())
    job = SimpleNamespace(
        id=uuid4(),
        client_id=client.id,
        assessment_year="2026-27",
        result=None,
        current_step=None,
        status="running",
        error_code="old",
        error_message="old",
        worker_id="worker",
        completed_at=None,
    )
    monkeypatch.setattr(job_mod.settings, "PORTAL_AUTOMATION_DRY_RUN", True)
    monkeypatch.setattr(
        job_mod, "run_login", AsyncMock(return_value=LoginOutcome.SUCCESS)
    )
    monkeypatch.setattr(job_mod, "run_logout", AsyncMock(return_value=True))
    monkeypatch.setattr(job_mod, "get_client", AsyncMock(return_value=client))

    asyncio.run(job_mod.run_download_form67_job(None, job, workflow="DOWNLOAD_FORM67"))
    assert job.status == "completed"
    assert job.result["dry_run"] is True
    assert job.result["assessment_year"] == "2026-27"
    assert job.result["form67_pdf_s3_key"] is None
    assert job.result["assessment_years"] == ["2026-27"]


def test_download_form67_job_stores_pdf(monkeypatch) -> None:
    from app.portal.actions.download_form67 import Form67PdfScrape
    from app.portal.actions.login_outcomes import LoginOutcome
    from app.portal.page_open import PageOpen
    from app.portal.workflows import download_form67_job as job_mod

    client_id = uuid4()
    client = SimpleNamespace(id=client_id)
    job = SimpleNamespace(
        id=uuid4(),
        client_id=client_id,
        assessment_year="2026-27",
        result=None,
        current_step=None,
        status="running",
        error_code=None,
        error_message=None,
        worker_id="worker",
        completed_at=None,
    )
    pdf = b"%PDF-1.4 form67"
    scrape = Form67PdfScrape(
        assessment_year="2026-27",
        status="downloaded",
        payload=pdf,
        filing_date="18-Dec-2026",
        filing_type="Original",
        acknowledgement_no="647263250181226",
        form67_status="Successfully e-Verified",
        filed_by="SELF",
    )

    class _Attempts:
        def __init__(self, page) -> None:
            self.page = page

        async def read(self, _fn):
            return PageOpen(kind="data", value=scrape)

    fake_page = SimpleNamespace(
        screenshot=AsyncMock(return_value=b"png"),
        url="https://eportal.example/",
    )

    class _FakePlaywright:
        async def start(self):
            return self

        async def stop(self):
            return None

    class _FakeBrowser:
        async def close(self):
            return None

    async def _launch(_pw):
        return _FakeBrowser(), fake_page

    monkeypatch.setattr(job_mod.settings, "PORTAL_AUTOMATION_DRY_RUN", False)
    monkeypatch.setattr(
        job_mod, "run_login", AsyncMock(return_value=LoginOutcome.SUCCESS)
    )
    monkeypatch.setattr(job_mod, "run_logout", AsyncMock(return_value=True))
    monkeypatch.setattr(job_mod, "get_client", AsyncMock(return_value=client))
    monkeypatch.setattr(job_mod, "PageAttempts", _Attempts)
    monkeypatch.setattr(job_mod, "upload_screenshot", AsyncMock(return_value=None))
    monkeypatch.setattr(
        job_mod,
        "upload_form67_pdf",
        AsyncMock(
            return_value=f"portal-automation/form67/{client_id}/2026-27/form67.pdf"
        ),
    )
    monkeypatch.setattr(
        "playwright.async_api.async_playwright",
        lambda: _FakePlaywright(),
    )
    monkeypatch.setattr("app.portal.browser.launch_portal_page", _launch)

    asyncio.run(job_mod.run_download_form67_job(None, job, workflow="DOWNLOAD_FORM67"))
    assert job.status == "completed"
    assert job.result["status"] == "downloaded"
    assert job.result["acknowledgement_no"] == "647263250181226"
    assert job.result["file_name"] == "Form67_2026-27.pdf"
    assert job.result["form67_pdf_s3_key"].endswith("/2026-27/form67.pdf")
    assert job.result["years"][0]["year_status"] == "downloaded"


def test_download_form67_job_dry_run_keeps_selected_years(monkeypatch) -> None:
    from app.portal.actions.login_outcomes import LoginOutcome
    from app.portal.workflows import download_form67_job as job_mod

    client = SimpleNamespace(id=uuid4())
    job = SimpleNamespace(
        id=uuid4(),
        client_id=client.id,
        assessment_year="2026-27",
        result={"assessment_years": ["2026-27", "2025-26"]},
        current_step=None,
        status="running",
        error_code=None,
        error_message=None,
        worker_id="worker",
        completed_at=None,
    )
    monkeypatch.setattr(job_mod.settings, "PORTAL_AUTOMATION_DRY_RUN", True)
    monkeypatch.setattr(
        job_mod, "run_login", AsyncMock(return_value=LoginOutcome.SUCCESS)
    )
    monkeypatch.setattr(job_mod, "run_logout", AsyncMock(return_value=True))
    monkeypatch.setattr(job_mod, "get_client", AsyncMock(return_value=client))

    asyncio.run(job_mod.run_download_form67_job(None, job, workflow="DOWNLOAD_FORM67"))
    assert job.status == "completed"
    assert job.result["assessment_years"] == ["2026-27", "2025-26"]
    assert [row["assessment_year"] for row in job.result["years"]] == [
        "2026-27",
        "2025-26",
    ]


def test_download_form67_job_stores_each_year(monkeypatch) -> None:
    from app.portal.actions.download_form67 import Form67PdfScrape
    from app.portal.actions.login_outcomes import LoginOutcome
    from app.portal.page_open import PageOpen
    from app.portal.workflows import download_form67_job as job_mod

    client_id = uuid4()
    client = SimpleNamespace(id=client_id)
    job = SimpleNamespace(
        id=uuid4(),
        client_id=client_id,
        assessment_year="2026-27",
        result={"assessment_years": ["2026-27", "2025-26"]},
        current_step=None,
        status="running",
        error_code=None,
        error_message=None,
        worker_id="worker",
        completed_at=None,
    )
    scrapes = {
        "2026-27": Form67PdfScrape(
            assessment_year="2026-27",
            status="downloaded",
            payload=b"%PDF-1.4 2026",
            filing_date="18-Dec-2026",
        ),
        "2025-26": Form67PdfScrape(
            assessment_year="2025-26",
            status="no_filing",
            error_code="FORM67_NOT_FILED",
            error_message="No Form 67 filing for A.Y. 2025-26.",
        ),
    }

    class _Attempts:
        def __init__(self, page) -> None:
            self.page = page
            self.opened = False

        async def read(self, fn):
            if not self.opened:
                self.opened = True
                return PageOpen(kind="data", value="opened")
            if not hasattr(self, "year_i"):
                self.year_i = 0
            year = ["2026-27", "2025-26"][self.year_i]
            self.year_i += 1
            scrape = scrapes[year]
            kind = "data" if scrape.status == "downloaded" else "empty"
            return PageOpen(kind=kind, empty_visible=kind == "empty", value=scrape)

    fake_page = SimpleNamespace(
        screenshot=AsyncMock(return_value=b"png"),
        url="https://eportal.example/",
    )

    class _FakePlaywright:
        async def start(self):
            return self

        async def stop(self):
            return None

    class _FakeBrowser:
        async def close(self):
            return None

    async def _launch(_pw):
        return _FakeBrowser(), fake_page

    async def _upload(_client_id, year, _payload):
        return f"portal-automation/form67/{client_id}/{year}/form67.pdf"

    monkeypatch.setattr(job_mod.settings, "PORTAL_AUTOMATION_DRY_RUN", False)
    monkeypatch.setattr(
        job_mod, "run_login", AsyncMock(return_value=LoginOutcome.SUCCESS)
    )
    monkeypatch.setattr(job_mod, "run_logout", AsyncMock(return_value=True))
    monkeypatch.setattr(job_mod, "get_client", AsyncMock(return_value=client))
    monkeypatch.setattr(job_mod, "PageAttempts", _Attempts)
    monkeypatch.setattr(job_mod, "upload_screenshot", AsyncMock(return_value=None))
    monkeypatch.setattr(job_mod, "upload_form67_pdf", _upload)
    monkeypatch.setattr(
        "playwright.async_api.async_playwright",
        lambda: _FakePlaywright(),
    )
    monkeypatch.setattr("app.portal.browser.launch_portal_page", _launch)

    asyncio.run(job_mod.run_download_form67_job(None, job, workflow="DOWNLOAD_FORM67"))
    assert job.status == "completed"
    assert job.result["status"] == "downloaded"
    assert job.result["years"][0]["form67_pdf_s3_key"].endswith("/2026-27/form67.pdf")
    assert job.result["years"][1]["year_status"] == "no_filing"


def test_download_form67_job_marks_later_years_skipped_on_drift(monkeypatch) -> None:
    from app.portal.actions.download_form67 import Form67PdfScrape
    from app.portal.actions.login_outcomes import LoginOutcome
    from app.portal.page_open import PageOpen
    from app.portal.workflows import download_form67_job as job_mod

    client_id = uuid4()
    client = SimpleNamespace(id=client_id)
    job = SimpleNamespace(
        id=uuid4(),
        client_id=client_id,
        assessment_year="2026-27",
        result={"assessment_years": ["2026-27", "2025-26"]},
        current_step=None,
        status="running",
        error_code=None,
        error_message=None,
        worker_id="worker",
        completed_at=None,
    )

    class _Attempts:
        def __init__(self, page) -> None:
            self.page = page
            self.opened = False

        async def read(self, fn):
            if not self.opened:
                self.opened = True
                return PageOpen(kind="data", value="opened")
            return PageOpen(
                kind="drift",
                value=Form67PdfScrape(
                    assessment_year="2026-27",
                    status="failed",
                    error_code="UI_DRIFT",
                    error_message="Could not open Form 67.",
                ),
            )

    fake_page = SimpleNamespace(
        screenshot=AsyncMock(return_value=b"png"),
        url="https://eportal.example/",
    )

    class _FakePlaywright:
        async def start(self):
            return self

        async def stop(self):
            return None

    class _FakeBrowser:
        async def close(self):
            return None

    async def _launch(_pw):
        return _FakeBrowser(), fake_page

    monkeypatch.setattr(job_mod.settings, "PORTAL_AUTOMATION_DRY_RUN", False)
    monkeypatch.setattr(
        job_mod, "run_login", AsyncMock(return_value=LoginOutcome.SUCCESS)
    )
    monkeypatch.setattr(job_mod, "run_logout", AsyncMock(return_value=True))
    monkeypatch.setattr(job_mod, "get_client", AsyncMock(return_value=client))
    monkeypatch.setattr(job_mod, "PageAttempts", _Attempts)
    monkeypatch.setattr(job_mod, "upload_screenshot", AsyncMock(return_value=None))
    monkeypatch.setattr(
        "playwright.async_api.async_playwright",
        lambda: _FakePlaywright(),
    )
    monkeypatch.setattr("app.portal.browser.launch_portal_page", _launch)

    asyncio.run(job_mod.run_download_form67_job(None, job, workflow="DOWNLOAD_FORM67"))
    assert job.status == "failed"
    assert [row["year_status"] for row in job.result["years"]] == ["failed", "skipped"]
