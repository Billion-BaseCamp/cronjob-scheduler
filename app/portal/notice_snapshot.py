"""Write the latest harvest onto client_notices, then email the advisor.

The table is one row per client + source. Success replaces that source only.
Failure updates the last-attempt columns and leaves the previous notices.

Email goes out when the job completed and found notices needing action,
whoever started it, except ``cron-silent`` runs and a scheduled outstanding-
demand check. That monthly run emails each RM after the batch finishes.
A per-client mail is skipped when every pending notice was already emailed
for this client in the last ``ALERT_REPEAT_HOURS``. Section 139(9) is emailed
once: its DIN is kept on the client_notices row, and a later check leaves
that DIN out of the mail. That lookup runs only when this harvest actually
has a 139(9). Login problems are not emailed: an empty ``clients.it_portal_pass``
already marks the client as needing a password. A send failure never fails the job.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Optional

from sqlalchemy.dialects.postgresql import insert

from app.portal.notice_alerts import (
    ALERT_REPEAT_HOURS,
    actionable_notices,
    alert_key,
    alert_keys,
    already_alerted,
    client_display_name,
    drop_already_emailed_once,
    email_once_notices,
    emails_allowed,
    is_scheduled,
    render_action_required_email,
)
from app.portal.notice_watchlist import sync_watchlist

logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _for_your_action_count(job) -> Optional[int]:
    result = job.result if isinstance(getattr(job, "result", None), dict) else {}
    raw = result.get("for_your_action_count")
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw
    return None


def _stamp_alert(job, **fields: Any) -> None:
    result = dict(job.result) if isinstance(job.result, dict) else {}
    result.update(fields)
    job.result = result


async def _advisor_email(db, client) -> tuple[Optional[str], Optional[str]]:
    from sqlalchemy import select

    from nucleus.models.common_models.advisor import Advisor
    from nucleus.models.common_models.login import Login

    advisor_id = getattr(client, "advisor_id", None)
    if advisor_id is None and getattr(client, "parent_id", None):
        from app.portal.store import get_client

        parent = await get_client(db, client.parent_id)
        advisor_id = getattr(parent, "advisor_id", None) if parent else None
    if advisor_id is None:
        return None, None
    result = await db.execute(
        select(Login.email, Advisor.first_name)
        .join(Advisor, Advisor.id == Login.advisor_id)
        .where(
            Login.advisor_id == advisor_id,
            Login.email.isnot(None),
            Login.email.like("%@%"),
        )
        .limit(1)
    )
    row = result.first()
    if row is None:
        return None, None
    return (row.email or "").strip() or None, (row.first_name or "").strip() or None


def _client_notice_model():
    from nucleus.models.portal_automation.client_notice import ClientNotice

    return ClientNotice


def _has_emailed_once_column(model) -> bool:
    return hasattr(model, "emailed_once_dins")


async def _load_emailed_once_dins(db, client_id, source: str) -> set[str]:
    """DINs already emailed once for this client. One row, not past jobs."""
    from sqlalchemy import select

    try:
        model = _client_notice_model()
    except ImportError:
        logger.error("client_notices model is not in the installed nucleus; once-only DINs unread")
        return set()
    if not _has_emailed_once_column(model):
        logger.error("client_notices.emailed_once_dins is missing; once-only DINs unread")
        return set()
    stmt = select(model.emailed_once_dins).where(
        model.client_id == client_id,
        model.source == source,
    )
    async with db.begin_nested():
        raw = (await db.execute(stmt)).scalar_one_or_none()
    if not isinstance(raw, list):
        return set()
    return {str(item).strip() for item in raw if str(item).strip()}


async def _remember_emailed_once_dins(db, client_id, source: str, dins: Iterable[str]) -> None:
    """Append newly emailed once-only DINs. Harvest upserts leave this list alone."""
    from sqlalchemy import select, update

    wanted = [str(din).strip() for din in dins if str(din).strip()]
    if not wanted:
        return
    try:
        model = _client_notice_model()
    except ImportError:
        logger.error("client_notices model is not in the installed nucleus; once-only DINs not saved")
        return
    if not _has_emailed_once_column(model):
        logger.error("client_notices.emailed_once_dins is missing; once-only DINs not saved")
        return
    try:
        async with db.begin_nested():
            current = (
                await db.execute(
                    select(model.emailed_once_dins).where(
                        model.client_id == client_id,
                        model.source == source,
                    )
                )
            ).scalar_one_or_none()
            merged = []
            seen: set[str] = set()
            for item in list(current or []) + wanted:
                key = str(item).strip()
                if not key or key in seen:
                    continue
                seen.add(key)
                merged.append(key)
            await db.execute(
                update(model)
                .where(model.client_id == client_id, model.source == source)
                .values(emailed_once_dins=merged)
            )
    except Exception:
        logger.exception("Could not save emailed-once DINs for client %s", client_id)


async def _recently_alerted(db, job) -> set[str]:
    """Pending-notice keys already emailed for this client and workflow."""
    from sqlalchemy import select

    from nucleus.models.portal_automation import PortalAutomationJob

    cutoff = _now() - timedelta(hours=ALERT_REPEAT_HOURS)
    stmt = select(PortalAutomationJob.result).where(
        PortalAutomationJob.client_id == job.client_id,
        PortalAutomationJob.workflow == job.workflow,
        PortalAutomationJob.id != job.id,
        PortalAutomationJob.completed_at >= cutoff,
        PortalAutomationJob.result["alert_emailed_at"].astext.isnot(None),
    )
    keys: set[str] = set()
    async with db.begin_nested():
        for result in (await db.execute(stmt)).scalars().all():
            if not isinstance(result, dict):
                continue
            stored = result.get("alert_keys")
            if isinstance(stored, list):
                keys.update(str(key) for key in stored)
            else:
                keys.update(alert_keys(actionable_notices(result.get("notices"))))
    return keys


async def _send(to_email: str, subject: str, text: str, html: str) -> bool:
    from app.clients.azure_email_client import AzureEmailClientError, get_azure_email_client
    from app.core.config import settings

    if not to_email:
        return False
    if not settings.AZURE_CLIENT_ID or not settings.EMAIL_SENDER:
        logger.info("Notice email skipped: Azure email is not configured")
        return False
    try:
        get_azure_email_client().send_mail(to_email, subject, text, body_html=html)
        return True
    except AzureEmailClientError:
        logger.exception("Notice email failed for %s", to_email)
        return False
    except Exception:
        logger.exception("Notice email failed for %s", to_email)
        return False


async def save_notice_snapshot(
    db,
    *,
    client_id,
    source: str,
    job_id,
    notices: Optional[list[dict[str, Any]]],
    error_code: Optional[str],
    error_message: Optional[str],
    fetched_at: Optional[datetime] = None,
) -> None:
    """Upsert one source. Missing model (nucleus not yet released) is logged, not raised."""
    try:
        from nucleus.models.portal_automation.client_notice import ClientNotice
    except ImportError:
        logger.error(
            "client_notices model is not in the installed nucleus; snapshot skipped"
        )
        return

    now = fetched_at or _now()
    if error_code:
        values = {
            "client_id": client_id,
            "source": source,
            "notices": [],
            "notice_count": 0,
            "action_required_count": 0,
            "fetched_at": None,
            "job_id": None,
            "last_attempt_at": now,
            "last_error_code": error_code,
            "last_error_message": (error_message or "")[:2000] or None,
        }
        update = {
            "last_attempt_at": now,
            "last_error_code": values["last_error_code"],
            "last_error_message": values["last_error_message"],
            "updated_at": now,
        }
    else:
        rows = list(notices or [])
        pending = actionable_notices(rows)
        values = {
            "client_id": client_id,
            "source": source,
            "notices": rows,
            "notice_count": len(rows),
            "action_required_count": len(pending),
            "fetched_at": now,
            "job_id": job_id,
            "last_attempt_at": now,
            "last_error_code": None,
            "last_error_message": None,
        }
        update = {
            "notices": values["notices"],
            "notice_count": values["notice_count"],
            "action_required_count": values["action_required_count"],
            "fetched_at": now,
            "job_id": job_id,
            "last_attempt_at": now,
            "last_error_code": None,
            "last_error_message": None,
            "updated_at": now,
        }

    stmt = insert(ClientNotice).values(**values)
    # WHERE belongs on ON CONFLICT DO UPDATE. Insert has no .where().
    # A slower older run must not replace a harvest that already finished.
    where = None
    if not error_code:
        where = (ClientNotice.fetched_at.is_(None)) | (ClientNotice.fetched_at < now)
    upsert = stmt.on_conflict_do_update(
        constraint="uq_client_notices_client_source",
        set_=update,
        where=where,
    )
    await db.execute(upsert)


async def record_notice_outcome(
    db,
    job,
    client,
    source: str,
    *,
    notices: Optional[list[dict[str, Any]]] = None,
    error_code: Optional[str] = None,
    error_message: Optional[str] = None,
) -> None:
    """Snapshot the outcome, update the weekly list, then email the advisor."""
    try:
        await save_notice_snapshot(
            db,
            client_id=job.client_id,
            source=source,
            job_id=job.id,
            notices=notices,
            error_code=error_code,
            error_message=error_message,
            fetched_at=getattr(job, "started_at", None) or _now(),
        )
    except Exception:
        logger.exception("Could not save client_notices for job %s", job.id)

    change = await sync_watchlist(
        db,
        job,
        source,
        notices=notices,
        error_code=error_code,
        open_count=_for_your_action_count(job),
    )
    if change:
        _stamp_alert(job, watchlist=change)

    requested_by = getattr(job, "requested_by_sub", None)
    if not emails_allowed(requested_by):
        return
    if source == "outstanding_demand" and is_scheduled(requested_by):
        return
    if error_code or (getattr(job, "status", None) or "") != "completed":
        return
    pending = actionable_notices(notices)
    if not pending:
        return

    mail_notices = list(pending)
    once_pending = email_once_notices(pending)
    if once_pending:
        try:
            emailed_once = await _load_emailed_once_dins(db, job.client_id, source)
        except Exception:
            logger.exception("Once-only DIN lookup failed for job %s; sending anyway", job.id)
            emailed_once = set()
        mail_notices = drop_already_emailed_once(pending, emailed_once)
        if not mail_notices:
            logger.info("Notice email skipped (once-only DINs already emailed) job=%s", job.id)
            _stamp_alert(job, alert_error="once-only notices already emailed")
            return

    keys = alert_keys(mail_notices)
    try:
        recent = await _recently_alerted(db, job)
    except Exception:
        logger.exception("Recent alert lookup failed for job %s; sending anyway", job.id)
        recent = set()
    if already_alerted(keys, recent):
        logger.info("Notice email skipped (already sent in the last %sh) job=%s", ALERT_REPEAT_HOURS, job.id)
        _stamp_alert(job, alert_error="already emailed recently")
        return

    try:
        email, first_name = await _advisor_email(db, client)
    except Exception:
        logger.exception("Advisor lookup failed for job %s", job.id)
        _stamp_alert(job, alert_error="advisor lookup failed")
        return
    if not email:
        logger.info("Notice email skipped (no advisor email) job=%s", job.id)
        _stamp_alert(job, alert_error="no advisor email")
        return

    subject, text, html = render_action_required_email(
        client_name=client_display_name(client),
        pan=getattr(client, "pan_number", None),
        source=source,
        notices=mail_notices,
        advisor_first_name=first_name,
        checked_at=_now(),
        scheduled=is_scheduled(requested_by),
    )
    sent = await _send(email, subject, text, html)
    if sent:
        _stamp_alert(
            job, alert_emailed_at=_now().isoformat(), alert_error=None, alert_keys=keys
        )
        await _remember_emailed_once_dins(
            db,
            job.client_id,
            source,
            [alert_key(notice) for notice in email_once_notices(mail_notices)],
        )
        logger.info("Notice email sent job=%s to=%s", job.id, email)
    else:
        _stamp_alert(job, alert_error="email not sent")
