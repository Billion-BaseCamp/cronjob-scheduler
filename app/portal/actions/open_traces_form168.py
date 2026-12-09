"""Open Form 168 / TRACES Annual Tax Statement from e-filing.

Portal path (Dec 2025+):
  1. Return to Dashboard (My Profile leaves the tiles/menus).
  2. e-File → Income Tax Returns → ``View ATS (TDS/TCS) from TY 2026-27``.
     Never click ``View ATS … up to AY …`` or Form 26AS / Act 1961.
  3. Land on TDS TRACES dashboard (new tab or same tab).
  4. Click ``View/Download Form 168/Annual Tax Statement``.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass

from playwright.async_api import Page, TimeoutError as PlaywrightTimeout

logger = logging.getLogger(__name__)

_PAGE_TIMEOUT_MS = 20_000
_POPUP_TIMEOUT_S = 30.0
_POLL_MS = 250

DASHBOARD_SELECTOR = "a#Dashboard"
E_FILE_SELECTOR = "a#e-File"
_MENU_ITEM = "button.mat-mdc-menu-item"

# Current portal leaf (e-File → Income Tax Returns).
# Avoid literal "/" in the pattern — Playwright role selectors use /regex/ and break on it.
_ATS_FROM_TY_LINK = re.compile(
    r"View\s+ATS\s*\(\s*TDS\s*.\s*TCS\s*\)\s*from\s+TY\s+20\d{2}\s*-?\s*\d{2}",
    re.I,
)
# Older leaf kept as fallback while some accounts still show it.
_FORM_168_LINK = re.compile(
    r"View\s+Form\s+168\s*,?\s*Income\s+Tax\s+Act\s+2025|"
    r"Form\s+168\s*,?\s*(?:Income\s+Tax\s+)?Act\s+2025",
    re.I,
)
# Explicit rejects: prior-year ATS and legacy Form 26AS.
_REJECT_LEGACY = re.compile(
    r"up\s+to\s+AY|"
    r"Act\s+1961|"
    r"View\s+Form\s+26AS|"
    r"Form\s+26AS",
    re.I,
)
_ATS_CARD = re.compile(
    # Use "." instead of "/" so Playwright role /regex/ selectors stay valid.
    r"View\s*.\s*Download\s+Form\s+168\s*.\s*Annual\s+Tax\s+Statement|"
    r"View\s*.\s*Download\s+Annual\s+Tax\s+Statement|"
    r"Form\s+168\s*.\s*Annual\s+Tax\s+Statement|"
    r"Annual\s+Tax\s+Statement",
    re.I,
)
_TRACES_HINT = re.compile(
    r"TRACES|Welcome\s+Taxpayer|Annual\s+Tax\s+Statement|form26AsAtsScreen",
    re.I,
)
_TRACES_LOGOUT = re.compile(r"^\s*Logout\s*$", re.I)
_INCOME_TAX_RETURNS = re.compile(r"Income\s+Tax\s+Returns", re.I)
_INCOME_TAX_FORMS = re.compile(r"Income\s+Tax\s+Forms", re.I)
_MENU_POLL_MS = 100
_AFTER_SUBMENU_MS = 3_000
_TOPLEVEL_FALLBACK_MS = 600


@dataclass
class TracesPages:
    page: Page | None = None
    error_code: str | None = None
    message: str | None = None


async def _visible_text(page: Page, pattern: re.Pattern[str], timeout: int = 1_500) -> bool:
    try:
        return await page.get_by_text(pattern).first.is_visible(timeout=timeout)
    except PlaywrightTimeout:
        return False


async def _is_traces(page: Page) -> bool:
    url = (page.url or "").lower()
    if "tdscpc.gov.in" in url or "traces" in url:
        return True
    try:
        body = await page.locator("body").inner_text(timeout=2_000)
    except Exception:
        return False
    return bool(_TRACES_HINT.search(body or ""))


async def _take_opened_page(page: Page, opened: list[Page]) -> Page | None:
    if opened:
        tab = opened[-1]
        try:
            await tab.wait_for_load_state("domcontentloaded")
        except PlaywrightTimeout:
            logger.warning("Form 168 / TRACES tab did not finish loading url=%s", tab.url)
        logger.info("Form 168 opened in a new tab url=%s", tab.url)
        return tab
    if await _is_traces(page):
        logger.info("Form 168 opened in the current tab url=%s", page.url)
        return page
    return None


async def _go_dashboard(page: Page) -> None:
    """My Profile / deep links hide dashboard tiles — ATS lives under e-File there."""
    if "/dashboard" in (page.url or "") and "myProfile" not in (page.url or ""):
        return
    dash = page.locator(DASHBOARD_SELECTOR)
    try:
        if await dash.count() and await dash.first.is_visible(timeout=2_000):
            logger.info("Opening Dashboard before Form 168 / ATS")
            await dash.first.click()
            try:
                await page.wait_for_url(
                    re.compile(r".*#/dashboard(?:$|/|\?)"), timeout=5_000
                )
            except PlaywrightTimeout:
                await page.wait_for_timeout(800)
    except PlaywrightTimeout:
        logger.warning("Dashboard control not clickable url=%s", page.url)


def _is_ats_from_ty_menu_label(text: str | None) -> bool:
    """Accept current ATS-from-TY leaf (or legacy Form 168 Act 2025); never prior-year/26AS."""
    label = (text or "").strip()
    if not label:
        return False
    if _REJECT_LEGACY.search(label):
        return False
    return bool(_ATS_FROM_TY_LINK.search(label) or _FORM_168_LINK.search(label))


# Back-compat alias used by unit tests.
_is_form_168_act_2025_label = _is_ats_from_ty_menu_label


async def _locator_label(locator) -> str:
    try:
        text = (await locator.inner_text(timeout=500) or "").strip()
        if text:
            return re.sub(r"\s+", " ", text)
    except Exception:
        pass
    try:
        return ((await locator.get_attribute("aria-label")) or "").strip()
    except Exception:
        return ""


async def _find_ats_menu_locator(page: Page):
    """Return ATS-from-TY (or legacy Form 168 Act 2025) control if present."""
    # Prefer filter(has_text=…) over get_by_role(name=regex); TDS/TCS slashes break
    # Playwright's /regex/ role selector encoding.
    candidates = [
        page.locator(_MENU_ITEM).filter(has_text=_ATS_FROM_TY_LINK),
        page.locator(_MENU_ITEM).filter(has_text=_FORM_168_LINK),
        page.get_by_role("menuitem").filter(has_text=_ATS_FROM_TY_LINK),
        page.get_by_role("menuitem").filter(has_text=_FORM_168_LINK),
        page.get_by_role("button").filter(has_text=_ATS_FROM_TY_LINK),
        page.get_by_role("link").filter(has_text=_ATS_FROM_TY_LINK),
        page.get_by_text(_ATS_FROM_TY_LINK),
        page.get_by_text(_FORM_168_LINK),
    ]
    for loc in candidates:
        count = await loc.count()
        for i in range(count):
            item = loc.nth(i)
            label = await _locator_label(item)
            if not _is_ats_from_ty_menu_label(label):
                continue
            try:
                if await item.is_visible(timeout=400):
                    return item
            except PlaywrightTimeout:
                continue
            except Exception:
                continue
    return None


async def _wait_for_ats_menu(page: Page, timeout_ms: int) -> object | None:
    deadline = time.monotonic() + (timeout_ms / 1000.0)
    while time.monotonic() < deadline:
        found = await _find_ats_menu_locator(page)
        if found is not None:
            return found
        await page.wait_for_timeout(_MENU_POLL_MS)
    return None


async def _open_submenu(page: Page, pattern: re.Pattern[str], label: str) -> bool:
    """Hover/expand a Material nested menu trigger (Income Tax Returns / Forms)."""
    item = page.locator(_MENU_ITEM).filter(has_text=pattern)
    if not await item.count():
        item = page.get_by_role("menuitem", name=pattern)
    if not await item.count():
        return False
    try:
        target = item.first
        await target.wait_for(state="visible", timeout=5_000)
        expanded = await target.get_attribute("aria-expanded")
        if expanded == "true":
            logger.info("%s submenu already expanded", label)
            return True

        logger.info("Opening %s submenu via hover", label)
        await target.hover()
        await page.wait_for_timeout(200)
        expanded = await target.get_attribute("aria-expanded")
        if expanded == "true":
            return True

        try:
            await target.focus()
            await page.keyboard.press("ArrowRight")
            await page.wait_for_timeout(200)
            expanded = await target.get_attribute("aria-expanded")
            if expanded == "true":
                return True
        except Exception:
            pass

        logger.info("%s hover did not expand; clicking submenu trigger", label)
        await target.click()
        return True
    except Exception:
        logger.exception("%s submenu open failed", label)
        return False


async def _reveal_ats_menus(page: Page) -> None:
    """Open e-File → Income Tax Returns and surface View ATS from TY …"""
    await _go_dashboard(page)

    efile = page.locator(E_FILE_SELECTOR)
    if not await efile.count():
        return

    try:
        logger.info("Opening e-File for ATS / Form 168")
        await efile.first.click()
        if await _wait_for_ats_menu(page, _TOPLEVEL_FALLBACK_MS) is not None:
            logger.info("ATS / Form 168 leaf visible under e-File")
            return

        # Primary path on current portal.
        if await _open_submenu(page, _INCOME_TAX_RETURNS, "Income Tax Returns"):
            if await _wait_for_ats_menu(page, _AFTER_SUBMENU_MS) is not None:
                logger.info("ATS leaf visible under Income Tax Returns")
                return

        # Fallback for accounts that still nest under Income Tax Forms.
        if await _open_submenu(page, _INCOME_TAX_FORMS, "Income Tax Forms"):
            if await _wait_for_ats_menu(page, _AFTER_SUBMENU_MS) is not None:
                logger.info("ATS / Form 168 leaf visible under Income Tax Forms")
                return
    except Exception:
        logger.exception("e-File ATS reveal failed")


async def _click_ats_menu_target(page: Page) -> Page | None:
    """Click ATS-from-TY (or legacy Form 168); return the TRACES page if it opens."""
    target = await _find_ats_menu_locator(page)
    if target is None:
        return None
    try:
        if not await target.is_visible(timeout=500):
            return None
    except PlaywrightTimeout:
        return None

    label = await _locator_label(target)
    if not _is_ats_from_ty_menu_label(label):
        logger.warning("Refusing non-ATS-from-TY menu leaf label=%r", label)
        return None

    opened: list[Page] = []

    def _on_page(new_page: Page) -> None:
        opened.append(new_page)

    context = page.context
    context.on("page", _on_page)
    try:
        logger.info("Clicking ATS / Form 168 entry label=%r", label)
        await target.click()
        deadline = time.monotonic() + _POPUP_TIMEOUT_S
        while time.monotonic() < deadline:
            tab = await _take_opened_page(page, opened)
            if tab is not None:
                return tab
            await page.wait_for_timeout(_POLL_MS)
    finally:
        context.remove_listener("page", _on_page)
    return None


async def _open_form_168_tab(page: Page) -> Page | None:
    await _go_dashboard(page)
    tab = await _click_ats_menu_target(page)
    if tab is not None:
        return tab

    await _reveal_ats_menus(page)
    tab = await _click_ats_menu_target(page)
    if tab is not None:
        return tab

    try:
        body = await page.locator("body").inner_text(timeout=3_000)
        sample = " | ".join(
            line.strip()
            for line in (body or "").splitlines()
            if re.search(r"168|26AS|TRACES|Annual\s+Tax|ATS|TY\s+20", line, re.I)
        )[:500]
        logger.warning(
            "ATS from TY / Form 168 link not visible url=%s hints=%s",
            page.url,
            sample or "(none)",
        )
    except Exception:
        logger.warning("ATS from TY / Form 168 link not visible url=%s", page.url)
    return None


def _frames(page: Page):
    """Main page plus iframes (TRACES taxpayer UI is often framed)."""
    return [page, *page.frames]


async def _enable_flutter_semantics(page: Page) -> bool:
    """Best-effort: some TRACES builds still use Flutter CanvasKit."""
    try:
        await page.wait_for_selector(
            "flt-glass-pane, canvas, flt-semantics-placeholder",
            timeout=3_000,
        )
    except PlaywrightTimeout:
        return False

    try:
        logger.info("Enabling Flutter accessibility semantics on TRACES")
        clicked = await page.evaluate(
            """() => {
              const el = document.querySelector(
                "flt-semantics-placeholder, [aria-label='Enable accessibility']"
              );
              if (!el) return false;
              el.click();
              return true;
            }"""
        )
        if not clicked:
            logger.warning("Flutter semantics placeholder not found")
        await page.wait_for_timeout(1_500)
    except Exception:
        logger.exception("Could not enable Flutter semantics")

    try:
        await page.wait_for_selector(
            "flt-semantics, [flt-semantics-node], flt-semantics-host",
            timeout=10_000,
        )
    except PlaywrightTimeout:
        pass
    return True


async def _wait_traces_ready(page: Page) -> object | None:
    """Return the page/frame once the TRACES dashboard / ATS card is visible."""
    await _enable_flutter_semantics(page)
    deadline = time.monotonic() + 90.0
    welcome_re = re.compile(r"Welcome\s+Taxpayer", re.I)
    while time.monotonic() < deadline:
        for frame in _frames(page):
            try:
                welcome = frame.get_by_text(welcome_re)
                ats = frame.get_by_text(_ATS_CARD)
                if await welcome.count() and await welcome.first.is_visible(timeout=400):
                    logger.info("TRACES dashboard ready url=%s", page.url)
                    return frame
                if await ats.count() and await ats.first.is_visible(timeout=400):
                    logger.info("TRACES ATS card ready url=%s", page.url)
                    return frame
                for name_re in (
                    re.compile(r"View.\s*Download\s+Form\s+168.\s*Annual\s+Tax\s+Statement", re.I),
                    re.compile(r"View.\s*Download\s+Annual\s+Tax\s+Statement", re.I),
                    re.compile(r"Annual\s+Tax\s+Statement", re.I),
                ):
                    role = frame.get_by_role("button").filter(has_text=name_re)
                    if await role.count() and await role.first.is_visible(timeout=400):
                        logger.info("TRACES ATS role ready url=%s", page.url)
                        return frame
                    link = frame.get_by_role("link").filter(has_text=name_re)
                    if await link.count() and await link.first.is_visible(timeout=400):
                        logger.info("TRACES ATS link ready url=%s", page.url)
                        return frame
            except Exception:
                continue
        await page.wait_for_timeout(_POLL_MS)
    logger.warning("TRACES UI not interactable url=%s", page.url)
    return None


async def _ats_form_visible(page: Page) -> bool:
    """True once Tax Year / Download Text / Proceed controls appear (HTML or Flutter)."""
    for form_scope in _frames(page):
        try:
            url = (getattr(form_scope, "url", None) or page.url or "").lower()
            if "form26asatsscreen" in url or "form26as" in url:
                return True
            ctrl = form_scope.get_by_text(
                re.compile(
                    r"Tax\s+Year|Download\s+Text|Download\s+PDF|"
                    r"Choose how you want to access|Proceed",
                    re.I,
                )
            )
            if await ctrl.count() and await ctrl.first.is_visible(timeout=300):
                return True
        except Exception:
            continue
    return False


async def _open_ats_card(page: Page) -> bool:
    try:
        await page.wait_for_load_state("domcontentloaded")
    except PlaywrightTimeout:
        pass

    # Menu leaf can land directly on form26AsAtsScreen.
    if await _ats_form_visible(page):
        logger.info("Already on ATS form screen url=%s", page.url)
        return True

    frame = await _wait_traces_ready(page)
    scopes = [frame] if frame is not None else _frames(page)

    for scope in scopes:
        if scope is None:
            continue
        selectors = [
            scope.get_by_role("button").filter(
                has_text=re.compile(r"View.\s*Download\s+Form\s+168", re.I)
            ),
            scope.get_by_role("button").filter(
                has_text=re.compile(
                    r"View.\s*Download\s+Form\s+168.\s*Annual\s+Tax\s+Statement", re.I
                )
            ),
            scope.get_by_role("button").filter(
                has_text=re.compile(r"View.\s*Download\s+Annual\s+Tax\s+Statement", re.I)
            ),
            scope.get_by_role("link").filter(has_text=_ATS_CARD),
            scope.get_by_text(
                re.compile(r"View\s*.\s*Download\s+Form\s+168\s*.\s*Annual", re.I)
            ),
            scope.get_by_text(_ATS_CARD),
            scope.locator("[flt-semantics-node]").filter(has_text=_ATS_CARD),
            scope.locator(".card, mat-card, .dashboard-card, a, button").filter(
                has_text=re.compile(r"Form\s+168|Annual\s+Tax\s+Statement", re.I)
            ),
        ]
        for card in selectors:
            try:
                if await card.count() == 0:
                    continue
                await card.first.wait_for(state="visible", timeout=10_000)
            except PlaywrightTimeout:
                continue
            logger.info("Clicking View/Download Form 168 / Annual Tax Statement")
            try:
                await card.first.click(timeout=5_000)
            except Exception:
                await card.first.click(timeout=5_000, force=True)
            form_deadline = time.monotonic() + (_PAGE_TIMEOUT_MS / 1000.0)
            while time.monotonic() < form_deadline:
                if await _ats_form_visible(page):
                    return True
                await page.wait_for_timeout(_POLL_MS)
            logger.warning(
                "ATS form controls not confirmed after card click url=%s", page.url
            )
            return True

    try:
        samples: list[str] = []
        for scope in _frames(page):
            try:
                body = await scope.locator("body").inner_text(timeout=2_000)
            except Exception:
                continue
            samples.extend(
                line.strip()
                for line in (body or "").splitlines()
                if re.search(
                    r"ATS|26AS|168|Tax\s+Statement|Download|Taxpayer", line, re.I
                )
            )
        logger.warning(
            "ATS card not visible url=%s hints=%s",
            page.url,
            " | ".join(samples[:20]) or "(none)",
        )
    except Exception:
        logger.warning("ATS card not visible url=%s", page.url)
    return False


async def _save_debug_screenshot(page: Page, label: str) -> None:
    try:
        path = f"/tmp/form168_{label}.png"
        await page.screenshot(path=path, full_page=True)
        logger.info("Wrote Form 168 debug screenshot %s", path)
    except Exception:
        logger.exception("Could not write Form 168 debug screenshot")


async def open_traces_ats(page: Page) -> TracesPages:
    """From e-filing home, open TRACES ATS selection page."""
    traces = await _open_form_168_tab(page)
    if traces is None:
        await _save_debug_screenshot(page, "missing_link")
        return TracesPages(
            error_code="UI_DRIFT",
            message=(
                "Could not find View ATS (TDS/TCS) from TY 2026-27 on e-filing. "
                "Will not use View ATS up to AY … or Form 26AS / Act 1961."
            ),
        )
    if not await _open_ats_card(traces):
        await _save_debug_screenshot(traces, "traces_no_ats")
        return TracesPages(
            page=traces,
            error_code="UI_DRIFT",
            message=(
                "Could not open View/Download Form 168/Annual Tax Statement on TRACES."
            ),
        )
    return TracesPages(page=traces)


async def run_traces_logout(page: Page | None) -> bool:
    """Best-effort TRACES logout. Returns True when Logout was clicked."""
    if page is None:
        return False
    try:
        if page.is_closed():
            return False
    except Exception:
        return False

    try:
        logout = page.get_by_role("link", name=_TRACES_LOGOUT)
        if not await logout.count():
            logout = page.get_by_role("button", name=_TRACES_LOGOUT)
        if not await logout.count():
            logout = page.get_by_text(_TRACES_LOGOUT)
        if not await logout.count():
            logger.info("TRACES Logout control not found url=%s", page.url)
            return False
        await logout.first.click(timeout=5_000)
        logger.info("Clicked TRACES Logout")
        return True
    except Exception:
        logger.exception("TRACES logout failed")
        return False
