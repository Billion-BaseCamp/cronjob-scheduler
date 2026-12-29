"""Dashboard retries: three opens, then an empty screen or a failure."""

from __future__ import annotations

from app.portal.page_open import (
    DATA,
    DRIFT,
    EMPTY,
    FATAL,
    UNSETTLED,
    PageAttempts,
    PageOpen,
    classify_ais,
    classify_foreign_asset,
    classify_form67,
    classify_form67_download,
    classify_itr_download,
    classify_notice_harvest,
    classify_tax_statement,
    decide_page_open,
    finish_page_open,
    on_dashboard_home,
)


def _open(kind: str, *, empty_visible: bool = False) -> PageOpen:
    return PageOpen(kind, empty_visible=empty_visible, value=kind)


def test_dashboard_home_is_not_a_deeper_page() -> None:
    assert on_dashboard_home("https://eportal/#/dashboard")
    assert on_dashboard_home("https://eportal/#/dashboard/")
    assert not on_dashboard_home("https://eportal/#/dashboard/itrStatus")
    assert not on_dashboard_home(
        "https://eportal/#/response-to-outstanding-demand/master"
    )


def test_data_or_empty_screen_finishes_on_the_first_open() -> None:
    assert decide_page_open(_open(DATA), attempt=1) == "done"
    assert decide_page_open(_open(EMPTY, empty_visible=True), attempt=1) == "done"
    assert decide_page_open(_open(FATAL), attempt=1) == "done"


def test_loading_page_is_opened_again_until_the_third_try() -> None:
    stuck = _open(UNSETTLED, empty_visible=True)
    assert decide_page_open(stuck, attempt=1) == "again"
    assert decide_page_open(stuck, attempt=2) == "again"
    third = decide_page_open(stuck, attempt=3)
    assert third == "done"
    assert finish_page_open(stuck, third).kind == EMPTY


def test_third_open_with_no_answer_fails() -> None:
    blank = _open(UNSETTLED)
    assert decide_page_open(blank, attempt=3) == "drift"
    assert finish_page_open(blank, "drift").kind == DRIFT


def test_notice_harvests_treat_an_empty_list_as_nothing_found() -> None:
    assert classify_notice_harvest(ok=True, notice_count=2) == DATA
    assert classify_notice_harvest(ok=True, notice_count=0) == EMPTY
    assert classify_notice_harvest(ok=False, notice_count=0) == UNSETTLED


def test_itr_card_timeout_is_a_retry_and_a_loaded_year_with_no_return_is_empty() -> None:
    assert classify_itr_download(None) == DATA
    assert classify_itr_download("ITR_NOT_FILED") == EMPTY
    assert classify_itr_download("UI_DRIFT") == UNSETTLED
    assert classify_itr_download("DOWNLOAD_FAILED") == FATAL


def test_form67_empty_screen_is_not_a_stuck_page() -> None:
    assert classify_form67("not_filed", None) == EMPTY
    assert classify_form67("drift", None) == UNSETTLED
    assert classify_form67("opened", {"form67_filed": False}) == EMPTY
    assert classify_form67("opened", {"form67_filed": True}) == DATA
    assert classify_form67("opened", {"filter_failed": True}) == UNSETTLED
    assert classify_form67("opened", {"activity_verdict": "mismatch"}) == UNSETTLED
    assert classify_form67_download("downloaded", None) == DATA
    assert classify_form67_download("no_filing", "FORM67_NOT_FILED") == EMPTY
    assert classify_form67_download("failed", "UI_DRIFT") == UNSETTLED


def test_ais_no_data_is_empty_and_captcha_is_not_retried() -> None:
    assert classify_ais("downloaded") == DATA
    assert classify_ais("no_data") == EMPTY
    assert classify_ais("year_not_in_dropdown") == EMPTY
    assert classify_ais("page_drift") == UNSETTLED
    assert classify_ais("failed") == FATAL


def test_tax_statement_and_foreign_assets_share_the_empty_screen_rule() -> None:
    assert classify_tax_statement("downloaded") == DATA
    assert classify_tax_statement("no_data") == EMPTY
    assert classify_tax_statement("year_not_in_dropdown") == EMPTY
    assert classify_tax_statement("failed") == UNSETTLED
    assert classify_foreign_asset("downloaded") == DATA
    assert classify_foreign_asset("no_data") == EMPTY
    assert classify_foreign_asset("year_not_in_dropdown") == EMPTY
    assert classify_foreign_asset("page_drift") == UNSETTLED
    assert classify_foreign_asset("failed") == UNSETTLED


class _Locator:
    def __init__(self, clicks: list[str]) -> None:
        self._clicks = clicks

    @property
    def first(self) -> "_Locator":
        return self

    async def count(self) -> int:
        return 1

    async def is_visible(self, timeout: int = 0) -> bool:
        return True

    async def click(self) -> None:
        self._clicks.append("dashboard")


class _Page:
    def __init__(self) -> None:
        self.url = "https://eportal/#/response-to-outstanding-demand/master"
        self.clicks: list[str] = []

    def locator(self, _selector: str) -> _Locator:
        return _Locator(self.clicks)

    async def wait_for_url(self, _pattern: object, timeout: int = 0) -> None:
        return None

    async def wait_for_timeout(self, _ms: int) -> None:
        return None


async def test_three_opens_then_the_empty_screen_completes() -> None:
    page = _Page()
    looks = [
        PageOpen(UNSETTLED, empty_visible=True, value=1),
        PageOpen(UNSETTLED, empty_visible=True, value=2),
        PageOpen(UNSETTLED, empty_visible=True, value=3),
    ]

    async def read_once(_reopened: bool) -> PageOpen:
        return looks.pop(0)

    result = await PageAttempts(page).read(read_once)
    assert result.kind == EMPTY
    assert result.value == 3
    assert looks == []
    assert page.clicks == ["dashboard", "dashboard"]


async def test_three_opens_with_no_answer_stop() -> None:
    page = _Page()
    calls = {"n": 0}

    async def read_once(_reopened: bool) -> PageOpen:
        calls["n"] += 1
        return PageOpen(UNSETTLED, value=calls["n"])

    result = await PageAttempts(page).read(read_once)
    assert result.kind == DRIFT
    assert result.value == 3
    assert calls["n"] == 3


async def test_a_second_read_gets_its_own_three_opens() -> None:
    page = _Page()
    calls = {"n": 0}
    attempts = PageAttempts(page)

    async def stuck(_reopened: bool) -> PageOpen:
        calls["n"] += 1
        return PageOpen(UNSETTLED, value=calls["n"])

    first = await attempts.read(stuck)
    assert first.kind == DRIFT
    assert calls["n"] == 3

    async def answers(_reopened: bool) -> PageOpen:
        calls["n"] += 1
        return PageOpen(EMPTY, empty_visible=True, value="none")

    second = await attempts.read(answers)
    assert second.kind == EMPTY
    assert second.value == "none"
    assert calls["n"] == 4


async def test_a_portal_answer_does_not_open_the_page_again() -> None:
    page = _Page()
    calls = {"n": 0}

    async def read_once(_reopened: bool) -> PageOpen:
        calls["n"] += 1
        return PageOpen(EMPTY, empty_visible=True, value="none")

    result = await PageAttempts(page).read(read_once)
    assert result.kind == EMPTY
    assert calls["n"] == 1
    assert page.clicks == []
