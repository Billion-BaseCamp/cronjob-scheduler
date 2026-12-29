"""Re-open a portal page from Dashboard when it does not settle.

Three opens total, including the first. The logged-in session stays open.
A page reload is not a retry. Login failures are not this helper's job.

A portal answer is data, or the portal's own empty screen. Both finish the
open. A page that is still loading, or that shows neither, is tried again.
After the third open, an empty screen still finishes as nothing found. A page
with neither answer fails the open.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

logger = logging.getLogger(__name__)

PAGE_OPENS = 3

DATA = "data"
EMPTY = "empty"
UNSETTLED = "unsettled"
FATAL = "fatal"
DRIFT = "drift"

_DASHBOARD_SELECTOR = "a#Dashboard"
_DASHBOARD_HOME = re.compile(r"#/dashboard/?(?:$|\?)")

ReadOnce = Callable[[bool], Awaitable["PageOpen"]]


@dataclass(frozen=True)
class PageOpen:
    """One look at a portal page.

    ``kind`` is ``data``, ``empty``, ``unsettled``, ``fatal``, or ``drift``.
    ``empty_visible`` means the portal's own nothing-found screen is on the
    page, including when a Loading control is still up. ``value`` is the
    workflow payload for that look.
    """

    kind: str
    empty_visible: bool = False
    value: Any = None


def on_dashboard_home(url: str) -> bool:
    """True on ``#/dashboard`` itself, not on a page under that path."""
    return _DASHBOARD_HOME.search(url or "") is not None and "myProfile" not in (
        url or ""
    )


def decide_page_open(
    opened: PageOpen, *, attempt: int, opens: int = PAGE_OPENS
) -> str:
    """``done`` to keep this look, ``again`` to open from Dashboard, ``drift`` to stop."""
    if opened.kind in {DATA, EMPTY, FATAL}:
        return "done"
    if attempt < opens:
        return "again"
    if opened.empty_visible:
        return "done"
    return "drift"


def finish_page_open(opened: PageOpen, decision: str) -> PageOpen:
    """Apply the stop rule to the last look."""
    if decision == "drift":
        return PageOpen(DRIFT, empty_visible=opened.empty_visible, value=opened.value)
    if opened.kind == UNSETTLED and opened.empty_visible:
        return PageOpen(EMPTY, empty_visible=True, value=opened.value)
    return opened


def classify_notice_harvest(*, ok: bool, notice_count: int) -> str:
    """e-Proceedings and outstanding demand, once the harvest has an answer."""
    if ok and notice_count:
        return DATA
    if ok:
        return EMPTY
    return UNSETTLED


def classify_itr_download(error_code: str | None) -> str:
    """A card timeout is unsettled. A loaded year with no return is empty."""
    if not error_code:
        return DATA
    if error_code == "ITR_NOT_FILED":
        return EMPTY
    if error_code == "UI_DRIFT":
        return UNSETTLED
    return FATAL


def classify_form67_download(status: str, error_code: str | None) -> str:
    """A stored PDF is data. No filing for the year is empty. A stuck list retries."""
    if status == "downloaded":
        return DATA
    if status == "no_filing":
        return EMPTY
    if error_code == "UI_DRIFT":
        return UNSETTLED
    return FATAL


def classify_form67(opened: str, status: dict[str, Any] | None) -> str:
    """``not_filed`` and a loaded list with no Form 67 are empty. A stuck page is not."""
    if opened == "not_filed":
        return EMPTY
    if opened != "opened":
        return UNSETTLED
    if not status:
        return UNSETTLED
    if (
        status.get("filter_failed")
        or status.get("details_failed")
        or status.get("activity_verdict") == "mismatch"
    ):
        return UNSETTLED
    if status.get("form67_filed") is False:
        return EMPTY
    return DATA


def classify_ais(status: str) -> str:
    """No AIS data is empty. A dialog that never opened is unsettled.

    A captcha or other download failure is fatal: the page already answered,
    and this helper does not repeat the captcha loop.
    """
    if status == "downloaded":
        return DATA
    if status in {"no_data", "year_not_in_dropdown"}:
        return EMPTY
    if status == "page_drift":
        return UNSETTLED
    return FATAL


def classify_tax_statement(status: str) -> str:
    """Form 168 / 26AS. No statement is empty. A control that did not finish is unsettled."""
    if status == "downloaded":
        return DATA
    if status in {"no_data", "year_not_in_dropdown"}:
        return EMPTY
    return UNSETTLED


def classify_foreign_asset(status: str) -> str:
    """No foreign-asset file is empty. A dropdown or dialog that did not finish is unsettled."""
    if status == "downloaded":
        return DATA
    if status in {"no_data", "year_not_in_dropdown"}:
        return EMPTY
    return UNSETTLED


class PageAttempts:
    """Run a page read up to ``PAGE_OPENS`` times, returning to Dashboard between tries."""

    def __init__(self, page: Any, *, opens: int = PAGE_OPENS) -> None:
        self.page = page
        self.opens = opens
        self.used = 0
        self._retry = False

    async def read(self, read_once: ReadOnce) -> PageOpen:
        # Each page, including each year in a multi-year job, gets its own three opens.
        self.used = 0
        self._retry = False
        last = PageOpen(UNSETTLED)
        while True:
            reopened = False
            if self._retry:
                if self.used >= self.opens:
                    return finish_page_open(last, "drift")
                await return_to_dashboard(self.page)
                self.used += 1
                reopened = True
                self._retry = False
                logger.info(
                    "Portal page unsettled; opening again from Dashboard (%s/%s)",
                    self.used,
                    self.opens,
                )
            elif self.used == 0:
                self.used = 1
            last = await read_once(reopened)
            decision = decide_page_open(last, attempt=self.used, opens=self.opens)
            if decision == "again":
                self._retry = True
                continue
            return finish_page_open(last, decision)


async def return_to_dashboard(page: Any) -> None:
    """Click Dashboard. Stay put when the home hash is already showing."""
    if page is None or on_dashboard_home(getattr(page, "url", "") or ""):
        return
    from playwright.async_api import TimeoutError as PlaywrightTimeout

    dash = page.locator(_DASHBOARD_SELECTOR)
    try:
        if await dash.count() and await dash.first.is_visible(timeout=2_000):
            logger.info("Opening Dashboard before the next portal page")
            await dash.first.click()
            try:
                await page.wait_for_url(_DASHBOARD_HOME, timeout=5_000)
            except PlaywrightTimeout:
                await page.wait_for_timeout(800)
                if not on_dashboard_home(getattr(page, "url", "") or ""):
                    logger.warning(
                        "Dashboard click did not open the home page url=%s",
                        getattr(page, "url", ""),
                    )
        else:
            logger.warning(
                "Dashboard control missing url=%s", getattr(page, "url", "")
            )
    except PlaywrightTimeout:
        logger.warning(
            "Dashboard control not clickable url=%s", getattr(page, "url", "")
        )
    except Exception:
        logger.warning(
            "Could not open Dashboard url=%s",
            getattr(page, "url", ""),
            exc_info=True,
        )
