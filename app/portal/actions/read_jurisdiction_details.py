"""Read My Profile → Jurisdiction Details.

The page is read-only. It shows the assessing officer for this PAN:
Area Code, AO Type, AO Number, Range Code, Jurisdiction, Email Id, and
Building Name.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass

from playwright.async_api import Page
from playwright.async_api import TimeoutError as PlaywrightTimeout

from app.core.config import settings
from app.portal.actions.logout import PROFILE_MENU_SELECTOR
from app.portal.page_open import (
    DATA,
    PageAttempts,
    PageOpen,
    UNSETTLED,
    on_dashboard_home,
    return_to_dashboard,
)

logger = logging.getLogger(__name__)

_MENU_TIMEOUT_MS = 20_000
_PAGE_TIMEOUT_S = 45.0
_LOAD_WAIT_S = 45.0
_SETTLE_S = 45.0
_POLL_S = 0.4
_MY_PROFILE = re.compile(r"^\s*My Profile\s*$")
_JURISDICTION = re.compile(r"^\s*Jurisdiction Details\s*$")
_AREA_CODE = re.compile(r"^\s*Area Code\s*$")
_LOADING_RE = re.compile(r"^\s*Loading\s*\.{0,3}\s*$")
_LOADER_SELECTOR = (
    "mat-spinner, mat-progress-spinner, "
    ".mat-mdc-progress-spinner, .mat-progress-spinner"
)
_PROFILE_URL = re.compile(r"myProfile", re.I)

FIELDS = (
    ("area_code", "Area Code"),
    ("ao_type", "AO Type"),
    ("ao_number", "AO Number"),
    ("range_code", "Range Code"),
    ("jurisdiction", "Jurisdiction"),
    ("email_id", "Email Id"),
    ("building_name", "Building Name"),
)
_NEXT_LABEL = re.compile(
    r"\s+(?:"
    + "|".join(re.escape(label) for _, label in FIELDS)
    + r")\s*[:\-]?\s*",
    re.I,
)


@dataclass
class JurisdictionDetails:
    area_code: str | None = None
    ao_type: str | None = None
    ao_number: str | None = None
    range_code: str | None = None
    jurisdiction: str | None = None
    email_id: str | None = None
    building_name: str | None = None
    error_code: str | None = None
    message: str | None = None

    def as_result(self) -> dict[str, str | None]:
        return {key: getattr(self, key) for key, _label in FIELDS}


def _clean(value: str | None) -> str | None:
    text = " ".join((value or "").split())
    return text or None


def parse_jurisdiction_text(text: str) -> JurisdictionDetails:
    """Pull the seven Jurisdiction Details values out of the page text."""
    flat = " ".join((text or "").split())
    # The page heading is "Jurisdiction Details". The field is "Jurisdiction".
    flat = re.sub(r"Jurisdiction Details", " ", flat, flags=re.I)
    flat = " ".join(flat.split())
    found = JurisdictionDetails()
    for key, label in FIELDS:
        match = re.search(
            rf"{re.escape(label)}\s*[:\-]?\s*(.*?)(?={_NEXT_LABEL.pattern}|$)",
            flat,
            re.I,
        )
        value = _clean(match.group(1) if match else None)
        if key == "email_id" and value:
            value = value.replace(" ", "")
        setattr(found, key, value)
    return found


def jurisdiction_answered(details: JurisdictionDetails) -> bool:
    """True when the page showed the assessing officer, not a blank card."""
    labels = {label.lower() for _key, label in FIELDS}
    values = (details.area_code, details.jurisdiction)
    if not all(values):
        return False
    return all(value.lower() not in labels for value in values if value)


async def _field_value(page: Page, label: str) -> str | None:
    """Value sits in the next ``body1`` block under the label."""
    block = page.locator("app-jurisdiction-details div.body2").filter(
        has_text=re.compile(rf"^\s*{re.escape(label)}\s*$")
    )
    if await block.count() == 0:
        return None
    value = block.first.locator(
        "xpath=following-sibling::div[contains(@class,'body1')]"
    )
    if await value.count() == 0:
        return None
    text = _clean(await value.first.inner_text())
    if label == "Email Id" and text:
        text = text.replace(" ", "")
    return text


async def read_jurisdiction_fields(page: Page) -> JurisdictionDetails:
    details = JurisdictionDetails()
    for key, label in FIELDS:
        setattr(details, key, await _field_value(page, label))
    return details


async def _any_visible(locator) -> bool:
    count = await locator.count()
    for index in range(min(count, 12)):
        try:
            if await locator.nth(index).is_visible():
                return True
        except Exception:
            continue
    return False


async def _first_visible(locator):
    count = await locator.count()
    for index in range(min(count, 12)):
        item = locator.nth(index)
        try:
            if await item.is_visible():
                return item
        except Exception:
            continue
    return None


async def _profile_loading(page: Page) -> bool:
    if await _any_visible(page.locator(_LOADER_SELECTOR)):
        return True
    return await _any_visible(page.get_by_text(_LOADING_RE))


async def _wait_for_idle(page: Page) -> bool:
    """Wait while the portal spinner is up. False when loading never stops."""
    deadline = time.monotonic() + _LOAD_WAIT_S
    while await _profile_loading(page):
        if time.monotonic() >= deadline:
            return False
        await asyncio.sleep(_POLL_S)
    return True


async def _wait_for_visible(page: Page, locator, *, timeout_s: float) -> object | None:
    """Return the first visible match. Loading extends the wait up to the load cap."""
    deadline = time.monotonic() + timeout_s
    load_deadline = time.monotonic() + _LOAD_WAIT_S
    while True:
        found = await _first_visible(locator)
        if found is not None and not await _profile_loading(page):
            return found
        now = time.monotonic()
        loading = await _profile_loading(page)
        if loading and now < load_deadline:
            await asyncio.sleep(_POLL_S)
            continue
        if now >= deadline and not loading:
            return None
        if loading and now >= load_deadline:
            return None
        await asyncio.sleep(_POLL_S)


async def _wait_for_values(page: Page) -> JurisdictionDetails:
    deadline = time.monotonic() + _SETTLE_S
    load_deadline = time.monotonic() + _LOAD_WAIT_S
    details = JurisdictionDetails()
    while True:
        details = await read_jurisdiction_fields(page)
        if jurisdiction_answered(details):
            return details
        now = time.monotonic()
        loading = await _profile_loading(page)
        if loading and now < load_deadline:
            await asyncio.sleep(_POLL_S)
            continue
        if now >= deadline and not loading:
            return details
        if loading and now >= load_deadline:
            return details
        await asyncio.sleep(_POLL_S)


async def open_jurisdiction_details(page: Page | None) -> str | None:
    """Profile menu → My Profile → Jurisdiction Details.

    Returns the step that failed, or None when Area Code is visible.
    A spinner keeps the current step waiting. The step fails only after
    loading has stopped and the control is still missing.
    """
    if settings.PORTAL_AUTOMATION_DRY_RUN:
        return None
    if page is None:
        return "page"
    step = "profile_menu"
    try:
        await page.locator(PROFILE_MENU_SELECTOR).click(timeout=_MENU_TIMEOUT_MS)
        step = "my_profile_menu"
        profile = page.locator("button.mat-mdc-menu-item").filter(has_text=_MY_PROFILE)
        await profile.first.wait_for(state="visible", timeout=_MENU_TIMEOUT_MS)
        await profile.first.click()
        step = "my_profile_page"
        await page.wait_for_url(_PROFILE_URL, timeout=_MENU_TIMEOUT_MS)
        if not await _wait_for_idle(page):
            logger.warning(
                "Jurisdiction Details did not open step=loading url=%s",
                getattr(page, "url", ""),
            )
            return "loading"
        step = "jurisdiction_menu"
        item = await _wait_for_visible(
            page, page.get_by_text(_JURISDICTION), timeout_s=_PAGE_TIMEOUT_S
        )
        if item is None:
            logger.warning(
                "Jurisdiction Details did not open step=%s url=%s",
                "loading" if await _profile_loading(page) else step,
                getattr(page, "url", ""),
            )
            return "loading" if await _profile_loading(page) else step
        await item.click()
        step = "jurisdiction_page"
        if not await _wait_for_idle(page):
            logger.warning(
                "Jurisdiction Details did not open step=loading url=%s",
                getattr(page, "url", ""),
            )
            return "loading"
        step = "area_code"
        area = await _wait_for_visible(
            page, page.get_by_text(_AREA_CODE), timeout_s=_PAGE_TIMEOUT_S
        )
        if area is None:
            failed = "loading" if await _profile_loading(page) else step
            logger.warning(
                "Jurisdiction Details did not open step=%s url=%s",
                failed,
                getattr(page, "url", ""),
            )
            return failed
        return None
    except PlaywrightTimeout:
        logger.warning(
            "Jurisdiction Details did not open step=%s url=%s",
            step,
            getattr(page, "url", ""),
        )
        return step


async def _read_once(page: Page | None, reopened: bool) -> PageOpen:
    if reopened and page is not None and not settings.PORTAL_AUTOMATION_DRY_RUN:
        if not on_dashboard_home(getattr(page, "url", "") or ""):
            await return_to_dashboard(page)
        if not on_dashboard_home(getattr(page, "url", "") or ""):
            logger.warning(
                "Jurisdiction retry did not return to Dashboard url=%s",
                getattr(page, "url", ""),
            )
            return PageOpen(
                UNSETTLED,
                value=JurisdictionDetails(
                    error_code="UI_DRIFT",
                    message=(
                        "Could not return to Dashboard before retrying "
                        "Jurisdiction Details."
                    ),
                ),
            )
    failed_step = await open_jurisdiction_details(page)
    if failed_step:
        return PageOpen(
            UNSETTLED,
            value=JurisdictionDetails(
                error_code="UI_DRIFT",
                message=(
                    "Could not open My Profile → Jurisdiction Details "
                    f"({failed_step})."
                ),
            ),
        )
    try:
        details = await _wait_for_values(page)
    except Exception:
        logger.warning("Could not read Jurisdiction Details fields", exc_info=True)
        return PageOpen(
            UNSETTLED,
            value=JurisdictionDetails(
                error_code="UI_DRIFT",
                message="Jurisdiction Details opened, but the page text could not be read.",
            ),
        )
    if jurisdiction_answered(details):
        return PageOpen(DATA, value=details)
    details.error_code = "UI_DRIFT"
    details.message = "Jurisdiction Details opened, but the assessing officer was not shown."
    return PageOpen(UNSETTLED, value=details)


async def read_jurisdiction_details(page: Page | None) -> JurisdictionDetails:
    if settings.PORTAL_AUTOMATION_DRY_RUN or page is None:
        return JurisdictionDetails()
    result = await PageAttempts(page).read(lambda reopened: _read_once(page, reopened))
    if isinstance(result.value, JurisdictionDetails) and result.kind == DATA:
        return result.value
    if isinstance(result.value, JurisdictionDetails):
        details = result.value
        details.error_code = details.error_code or "UI_DRIFT"
        details.message = details.message or (
            "Jurisdiction Details did not show the assessing officer."
        )
        return details
    return JurisdictionDetails(
        error_code="UI_DRIFT",
        message="Could not open My Profile → Jurisdiction Details.",
    )
