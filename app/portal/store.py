from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from nucleus.models import Client
from nucleus.models.portal_automation import (
    PortalAutomationBatch,
    PortalAutomationJob,
)
from sqlalchemy import and_, case, exists, func, not_, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

# Matches ``cron`` and ``cron-silent``. Advisors' manual checks are claimed first.
SCHEDULED_REQUESTED_BY_PATTERN = "cron%"
# An advisor is waiting in the credentials dialog. A single password check
# goes before other single jobs. A bulk password check waits with the batches.
PASSWORD_CHECK_WORKFLOW = "CHECK_PORTAL_PASSWORD"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def claim_rank_for(
    workflow: str,
    requested_by_sub: str | None,
    batch_id: object | None = None,
) -> int:
    """0 single password check, 1 other single job, 2 person batch, 3 scheduled run."""
    requested_by = requested_by_sub or ""
    if requested_by.startswith("cron"):
        return 3
    if batch_id is not None:
        return 2
    if workflow == PASSWORD_CHECK_WORKFLOW:
        return 0
    return 1


def queued_claim_statement():
    """Queued jobs safe to open a portal session for, in claim order."""
    requested_by = func.coalesce(PortalAutomationJob.requested_by_sub, "")
    scheduled = requested_by.like(SCHEDULED_REQUESTED_BY_PATTERN)
    single = PortalAutomationJob.batch_id.is_(None)
    claim_rank = case(
        (
            and_(
                not_(scheduled),
                single,
                PortalAutomationJob.workflow == PASSWORD_CHECK_WORKFLOW,
            ),
            0,
        ),
        (and_(not_(scheduled), single), 1),
        (not_(scheduled), 2),
        else_=3,
    )
    running_clients = (
        select(PortalAutomationJob.client_id)
        .where(PortalAutomationJob.status == "running")
        .distinct()
    )
    return (
        select(PortalAutomationJob)
        .outerjoin(
            PortalAutomationBatch,
            PortalAutomationJob.batch_id == PortalAutomationBatch.id,
        )
        .where(
            PortalAutomationJob.status == "queued",
            PortalAutomationJob.client_id.notin_(running_clients),
            or_(
                PortalAutomationBatch.id.is_(None),
                PortalAutomationBatch.paused_at.is_(None),
            ),
        )
        .order_by(claim_rank, PortalAutomationJob.created_at.asc())
        .limit(1)
        .with_for_update(skip_locked=True, of=PortalAutomationJob)
    )


async def claim_next_queued(
    db: AsyncSession, worker_id: str
) -> PortalAutomationJob | None:
    """Claim the next queued job that is safe to open a portal session for.

    A single password check goes first, because an advisor is waiting on it.
    Other single jobs go next, including a Blue AIS or 26AS sync. A batch
    started by a person goes after those single jobs. Scheduled runs go last,
    so a 1,200-client monthly run does not hold up an advisor's check.

    Skips clients that already have a ``running`` job so two Chromes never share
    a PAN (Dual Login). Uses a transaction advisory lock per client so two
    slots cannot claim two queued jobs for the same client in parallel.
    """
    row = (await db.execute(queued_claim_statement())).scalars().first()
    if row is None:
        return None

    # Serialize claims for this client across worker slots / processes.
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:cid))"),
        {"cid": str(row.client_id)},
    )
    still_busy = await db.scalar(
        select(
            exists().where(
                PortalAutomationJob.client_id == row.client_id,
                PortalAutomationJob.status == "running",
                PortalAutomationJob.id != row.id,
            )
        )
    )
    if still_busy:
        await db.rollback()
        return None

    if row.batch_id is not None:
        paused_at = await db.scalar(
            select(PortalAutomationBatch.paused_at).where(
                PortalAutomationBatch.id == row.batch_id
            )
        )
        if paused_at is not None:
            await db.rollback()
            return None

    now = _now()
    row.status = "running"
    row.started_at = now
    row.updated_at = now
    row.worker_id = worker_id
    row.attempt = (row.attempt or 0) + 1
    row.waiting_since = None
    # Commit before Playwright so heartbeat/sweeper can see ``running`` and
    # the FOR UPDATE lock is not held across the browser session.
    await db.commit()
    await db.refresh(row)
    return row


async def touch_running_heartbeat(db: AsyncSession, job_id: UUID) -> None:
    await db.execute(
        update(PortalAutomationJob)
        .where(
            PortalAutomationJob.id == job_id,
            PortalAutomationJob.status == "running",
        )
        .values(updated_at=_now())
    )


async def get_job(db: AsyncSession, job_id: UUID) -> PortalAutomationJob | None:
    stmt = select(PortalAutomationJob).where(PortalAutomationJob.id == job_id)
    return (await db.execute(stmt)).scalars().first()


async def get_client(db: AsyncSession, client_id: UUID) -> Client | None:
    return await db.get(Client, client_id)


async def list_stale_running(
    db: AsyncSession, cutoff: datetime
) -> list[PortalAutomationJob]:
    heartbeat = func.coalesce(
        PortalAutomationJob.updated_at, PortalAutomationJob.started_at
    )
    stmt = select(PortalAutomationJob).where(
        PortalAutomationJob.status == "running",
        heartbeat.is_not(None),
        heartbeat < cutoff,
    )
    return list((await db.execute(stmt)).scalars().all())
