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
from app.portal.page_open import DATA, PageAttempts, PageOpen, UNSETTLED

logger = logging.getLogger(__name__)

_MENU_TIMEOUT_MS = 20_000
_PAGE_TIMEOUT_MS = 20_000
_SETTLE_S = 20.0
_POLL_S = 0.4
_MY_PROFILE = re.compile(r"^\s*My Profile\s*$")
_JURISDICTION = re.compile(r"^\s*Jurisdiction Details\s*$")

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


async def _wait_for_values(page: Page) -> JurisdictionDetails:
    deadline = time.monotonic() + _SETTLE_S
    details = JurisdictionDetails()
    while True:
        details = await read_jurisdiction_fields(page)
        if jurisdiction_answered(details):
            return details
        if time.monotonic() >= deadline:
            return details
        await asyncio.sleep(_POLL_S)


async def open_jurisdiction_details(page: Page | None) -> bool:
    """Profile menu → My Profile → Jurisdiction Details."""
    if settings.PORTAL_AUTOMATION_DRY_RUN:
        return True
    if page is None:
        return False
    try:
        await page.locator(PROFILE_MENU_SELECTOR).click()
        profile = page.locator("button.mat-mdc-menu-item").filter(has_text=_MY_PROFILE)
        await profile.first.wait_for(state="visible", timeout=_MENU_TIMEOUT_MS)
        await profile.first.click()
        item = page.get_by_text(_JURISDICTION)
        await item.first.wait_for(state="visible", timeout=_PAGE_TIMEOUT_MS)
        await item.first.click()
        await page.get_by_text(re.compile(r"^\s*Area Code\s*$")).first.wait_for(
            state="visible",
            timeout=_PAGE_TIMEOUT_MS,
        )
        return True
    except PlaywrightTimeout:
        logger.warning(
            "Jurisdiction Details did not open url=%s", getattr(page, "url", "")
        )
        return False


async def _read_once(page: Page | None, _reopened: bool) -> PageOpen:
    if not await open_jurisdiction_details(page):
        return PageOpen(
            UNSETTLED,
            value=JurisdictionDetails(
                error_code="UI_DRIFT",
                message="Could not open My Profile → Jurisdiction Details.",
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
