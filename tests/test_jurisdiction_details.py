"""Jurisdiction Details parse and dry-run job."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

pytest.importorskip("playwright")
pytest.importorskip("nucleus")

from app.portal.actions.login_outcomes import LoginOutcome
from app.portal.actions.read_jurisdiction_details import (
    _read_once,
    jurisdiction_answered,
    open_jurisdiction_details,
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


class _Loc:
    def __init__(self, page: "_Page", name: str, visible: bool) -> None:
        self.page = page
        self.name = name
        self.visible = visible

    @property
    def first(self) -> "_Loc":
        return self

    def filter(self, has_text=None) -> "_Loc":
        return self

    def nth(self, _index: int) -> "_Loc":
        return self

    async def count(self) -> int:
        return 1 if self.visible else 0

    async def is_visible(self, timeout: int = 0) -> bool:
        return self.visible

    async def wait_for(self, state: str = "visible", timeout: int = 0) -> None:
        if not self.visible:
            from playwright.async_api import TimeoutError as PlaywrightTimeout

            raise PlaywrightTimeout(self.name)

    async def click(self, timeout: int = 0) -> None:
        self.page.clicks.append(self.name)
        if self.name == "jurisdiction":
            self.page.area_visible = True


class _Page:
    def __init__(self, *, jurisdiction_visible: bool = True) -> None:
        self.url = "https://eportal.incometax.gov.in/iec/foservices/#/dashboard"
        self.clicks: list[str] = []
        self.jurisdiction_visible = jurisdiction_visible
        self.area_visible = False
        self.loading = False
        self.dashboard_visible = True

    def locator(self, selector: str) -> _Loc:
        if "Dashboard" in selector:
            return _Loc(self, "dashboard", self.dashboard_visible)
        if "profileMenubtn" in selector:
            return _Loc(self, "profile_menu", True)
        if "mat-mdc-menu-item" in selector:
            return _Loc(self, "my_profile", True)
        if "spinner" in selector:
            return _Loc(self, "spinner", self.loading)
        return _Loc(self, selector, False)

    def get_by_text(self, pattern) -> _Loc:
        text = getattr(pattern, "pattern", str(pattern))
        if "Jurisdiction Details" in text:
            return _Loc(self, "jurisdiction", self.jurisdiction_visible)
        if "Area Code" in text:
            return _Loc(self, "area", self.area_visible)
        if "Loading" in text:
            return _Loc(self, "loading_text", self.loading)
        return _Loc(self, text, False)

    async def wait_for_url(self, _pattern, timeout: int = 0) -> None:
        if "myProfile" not in self.url:
            self.url = (
                "https://eportal.incometax.gov.in/iec/foservices/"
                "#/dashboard/myProfile/profileDetail"
            )


async def test_open_clicks_the_visible_jurisdiction_item(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.portal.actions.read_jurisdiction_details.settings.PORTAL_AUTOMATION_DRY_RUN",
        False,
    )
    page = _Page()
    assert await open_jurisdiction_details(page) is None
    assert "jurisdiction" in page.clicks
    assert page.area_visible


async def test_missing_sidebar_item_names_the_step(monkeypatch, caplog) -> None:
    monkeypatch.setattr(
        "app.portal.actions.read_jurisdiction_details.settings.PORTAL_AUTOMATION_DRY_RUN",
        False,
    )
    monkeypatch.setattr(
        "app.portal.actions.read_jurisdiction_details._PAGE_TIMEOUT_S", 0.05
    )
    monkeypatch.setattr(
        "app.portal.actions.read_jurisdiction_details._LOAD_WAIT_S", 0.05
    )
    page = _Page(jurisdiction_visible=False)
    with caplog.at_level("WARNING"):
        assert await open_jurisdiction_details(page) == "jurisdiction_menu"
    assert "step=jurisdiction_menu" in caplog.text
    assert "profileDetail" in caplog.text


async def test_retry_stops_when_dashboard_does_not_open(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.portal.actions.read_jurisdiction_details.settings.PORTAL_AUTOMATION_DRY_RUN",
        False,
    )
    page = _Page()
    page.url = (
        "https://eportal.incometax.gov.in/iec/foservices/"
        "#/dashboard/myProfile/profileDetail"
    )
    page.dashboard_visible = False
    opened = await _read_once(page, True)
    assert opened.kind == "unsettled"
    assert "Dashboard" in opened.value.message
    assert page.clicks == []
