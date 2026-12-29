"""Download the latest Form 67 PDF for one assessment year.

The Form 67 year list is already open. Filter that year, take the card
with the latest Filing Date, and click Download Form. Receipt and
attachments are left on the portal.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Locator
from playwright.async_api import Page
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from app.core.config import settings
from app.portal.actions.read_form67_status import (
    YEAR_LIST_SELECTOR,
    _LIST_FORM_NAME,
    _apply_ay_filter,
    _cards_for_year,
    _latest_card,
    _listed_form_name,
    parse_activity_text,
    result_count,
)
from app.portal.form67_pdf import is_form67_pdf

logger = logging.getLogger(__name__)

_DOWNLOAD_FORM_RE = re.compile(r"Download\s+Form", re.IGNORECASE)
_DOWNLOAD_CONTROL = "button, a, span.hyperLink"
_DOWNLOAD_TIMEOUT_S = 45.0
_CARD_TIMEOUT_MS = 15_000

FORM67_NOT_FILED = "FORM67_NOT_FILED"


@dataclass(frozen=True)
class Form67PdfScrape:
    assessment_year: str
    status: str
    payload: Optional[bytes] = None
    filing_date: Optional[str] = None
    filing_type: Optional[str] = None
    acknowledgement_no: Optional[str] = None
    form67_status: Optional[str] = None
    filed_by: Optional[str] = None
    error_code: Optional[str] = None
    error_message: Optional[str] = None


def no_filing_message(assessment_year: str) -> str:
    return f"No Form 67 filing for A.Y. {assessment_year}."


def _empty(
    ay: str,
    *,
    status: str,
    error_code: str | None = None,
    error_message: str | None = None,
) -> Form67PdfScrape:
    return Form67PdfScrape(
        assessment_year=ay,
        status=status,
        error_code=error_code,
        error_message=error_message,
    )


def card_download_fields(text: str) -> dict[str, Optional[str]]:
    """Filing labels from the year-list card. Missing labels stay empty."""
    parsed = parse_activity_text(text)
    filing_date = parsed.filing_date
    if filing_date is None:
        match = re.search(
            r"Filing Date\s*:?\s*(\d{1,2}-[A-Za-z]{3}-\d{4})",
            " ".join((text or "").split()),
            re.IGNORECASE,
        )
        filing_date = match.group(1) if match else None
    return {
        "filing_date": filing_date,
        "filing_type": parsed.filing_type,
        "acknowledgement_no": parsed.acknowledgement_no,
        "form67_status": parsed.status,
        "filed_by": parsed.filed_by,
    }


async def _download_form_button(card: Locator) -> Optional[Locator]:
    button = card.get_by_role("button", name=_DOWNLOAD_FORM_RE)
    if await button.count():
        return button.first
    control = card.locator(_DOWNLOAD_CONTROL).filter(has_text=_DOWNLOAD_FORM_RE)
    if await control.count():
        return control.first
    text = card.get_by_text(_DOWNLOAD_FORM_RE)
    if await text.count():
        return text.first
    return None


async def _read_download(download: Any) -> Optional[bytes]:
    handle = tempfile.NamedTemporaryFile(delete=False, suffix=".pdf")
    handle.close()
    try:
        await download.save_as(handle.name)
        return Path(handle.name).read_bytes()
    except Exception:
        logger.exception("Could not read the Form 67 PDF download")
        return None
    finally:
        try:
            os.remove(handle.name)
        except OSError:
            pass


async def _click_download_form(page: Page, card: Locator) -> Optional[bytes]:
    button = await _download_form_button(card)
    if button is None:
        logger.warning("Download Form is missing on the Form 67 card")
        return None

    loop = asyncio.get_running_loop()
    future: asyncio.Future = loop.create_future()

    def _on_download(download: Any) -> None:
        if future.done():
            return
        loop.call_soon_threadsafe(future.set_result, download)

    page.on("download", _on_download)
    try:
        logger.info("Clicking Download Form")
        await button.click()
        try:
            download = await asyncio.wait_for(asyncio.shield(future), _DOWNLOAD_TIMEOUT_S)
        except asyncio.TimeoutError:
            return None
        return await _read_download(download)
    finally:
        page.remove_listener("download", _on_download)


async def download_form67_pdf(page: Page | None, assessment_year: str) -> Form67PdfScrape:
    ay = assessment_year.strip()
    if settings.PORTAL_AUTOMATION_DRY_RUN:
        return _empty(ay, status="dry_run")
    if page is None:
        return _empty(
            ay,
            status="failed",
            error_code="UI_DRIFT",
            error_message="Form 67 year list is not open.",
        )

    listed = await _listed_form_name(page)
    if listed and _LIST_FORM_NAME.match(listed) is None:
        logger.warning("Opened %s year list instead of Form 67", listed)
        return _empty(
            ay,
            status="failed",
            error_code="UI_DRIFT",
            error_message="View Filed Forms opened a form other than Form 67.",
        )
    if not await _apply_ay_filter(page, ay):
        return _empty(
            ay,
            status="failed",
            error_code="UI_DRIFT",
            error_message=(
                "Form 67 year list opened, but the assessment-year filter "
                "did not complete."
            ),
        )

    list_text = await page.locator(YEAR_LIST_SELECTOR).inner_text()
    count = result_count(list_text)
    cards = await _cards_for_year(page, ay)
    card_count = await cards.count()
    if count is not None and count > 0 and card_count == 0:
        logger.warning(
            "Form 67 filter reported %s result(s) but no A.Y. %s card",
            count,
            ay,
        )
        return _empty(
            ay,
            status="failed",
            error_code="UI_DRIFT",
            error_message="Form 67 year list did not show the filtered card.",
        )
    if card_count == 0:
        logger.info("No Form 67 filing for A.Y. %s", ay)
        return _empty(
            ay,
            status="no_filing",
            error_code=FORM67_NOT_FILED,
            error_message=no_filing_message(ay),
        )

    card = await _latest_card(cards)
    if card is None:
        return _empty(
            ay,
            status="failed",
            error_code="UI_DRIFT",
            error_message="Form 67 cards for this year have no Filing Date.",
        )

    try:
        await card.wait_for(state="visible", timeout=_CARD_TIMEOUT_MS)
        fields = card_download_fields(await card.inner_text())
        payload = await _click_download_form(page, card)
    except (PlaywrightTimeoutError, PlaywrightError):
        logger.warning("Form 67 Download Form click failed", exc_info=True)
        payload = None
        fields = {
            "filing_date": None,
            "filing_type": None,
            "acknowledgement_no": None,
            "form67_status": None,
            "filed_by": None,
        }

    if not payload:
        return Form67PdfScrape(
            assessment_year=ay,
            status="failed",
            filing_date=fields.get("filing_date"),
            filing_type=fields.get("filing_type"),
            acknowledgement_no=fields.get("acknowledgement_no"),
            form67_status=fields.get("form67_status"),
            filed_by=fields.get("filed_by"),
            error_code="DOWNLOAD_FAILED",
            error_message=f"Download Form did not arrive for A.Y. {ay}.",
        )
    if not is_form67_pdf(payload):
        return Form67PdfScrape(
            assessment_year=ay,
            status="failed",
            filing_date=fields.get("filing_date"),
            filing_type=fields.get("filing_type"),
            acknowledgement_no=fields.get("acknowledgement_no"),
            form67_status=fields.get("form67_status"),
            filed_by=fields.get("filed_by"),
            error_code="DOWNLOAD_FAILED",
            error_message=f"Download Form for A.Y. {ay} was not a PDF.",
        )
    return Form67PdfScrape(
        assessment_year=ay,
        status="downloaded",
        payload=payload,
        filing_date=fields.get("filing_date"),
        filing_type=fields.get("filing_type"),
        acknowledgement_no=fields.get("acknowledgement_no"),
        form67_status=fields.get("form67_status"),
        filed_by=fields.get("filed_by"),
    )
