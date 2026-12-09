"""Enqueue DOWNLOAD_AIS_JSON for AXMPS4111M and poll until terminal status.

Run with the cron venv (same .env as the worker):

  ./venv/bin/python scripts/local_test_ais_axmps.py

Start the worker in another terminal first:

  ./venv/bin/uvicorn main:app --host 127.0.0.1 --port 8091 --workers 1
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select

from app.db.database import AsyncSessionLocal
from nucleus.models import Client
from nucleus.models.portal_automation import PortalAutomationJob

PAN = "AXMPS4111M"
FY = "2025-26"
WF = "DOWNLOAD_AIS_JSON"
POLL_SECONDS = 5
TIMEOUT_SECONDS = 900


async def main() -> None:
    async with AsyncSessionLocal() as db:
        client = (
            await db.execute(select(Client).where(Client.pan_number == PAN))
        ).scalar_one_or_none()
        if client is None:
            raise SystemExit(f"Client not found for PAN {PAN}")

        has_pw = bool(getattr(client, "it_portal_pass", None))
        print(f"client_id={client.id}")
        print(f"pan={client.pan_number}")
        print(f"has_portal_password={has_pw}")
        if not has_pw:
            raise SystemExit("No IT portal password saved for this PAN.")

        active = (
            await db.execute(
                select(PortalAutomationJob).where(
                    PortalAutomationJob.client_id == client.id,
                    PortalAutomationJob.workflow == WF,
                    PortalAutomationJob.assessment_year == FY,
                    PortalAutomationJob.status.in_(
                        [
                            "queued",
                            "running",
                            "waiting_for_password",
                            "waiting_for_otp",
                            "waiting_for_human",
                        ]
                    ),
                )
            )
        ).scalars().all()
        now = datetime.now(timezone.utc)
        for job in active:
            job.status = "cancelled"
            job.error_code = "SUPERSEDED"
            job.error_message = "Cancelled to retest AIS download locally"
            job.worker_id = None
            job.completed_at = now
            print(f"cancelled active job_id={job.id}")

        job = PortalAutomationJob(
            id=uuid4(),
            workflow=WF,
            client_id=client.id,
            assessment_year=FY,
            status="queued",
            requested_by_sub="local-ais-test",
            idempotency_key=f"local-ais-test:{client.id}:{FY}:{uuid4()}",
        )
        db.add(job)
        await db.commit()
        job_id = job.id
        print(f"enqueued job_id={job_id} fy={FY} workflow={WF}")

    elapsed = 0
    while elapsed <= TIMEOUT_SECONDS:
        async with AsyncSessionLocal() as db:
            row = await db.get(PortalAutomationJob, job_id)
            if row is None:
                raise SystemExit(f"Job disappeared: {job_id}")
            status = row.status
            step = row.current_step
            err = row.error_code
            msg = (row.error_message or "")[:240]
            result = row.result if isinstance(row.result, dict) else {}
            print(
                f"[{elapsed:>3}s] status={status} step={step} "
                f"error={err} result_status={result.get('status')}"
            )
            if status in {"completed", "failed", "timed_out", "cancelled"}:
                print("--- final ---")
                print(f"status={status}")
                print(f"error_code={err}")
                print(f"error_message={msg}")
                print(json.dumps(result, indent=2, default=str))
                # Portal download succeeded if we got bytes even when S3 is unset.
                if result.get("status") == "downloaded" or err == "S3_UPLOAD_FAILED":
                    print("VERDICT: portal AIS file download succeeded")
                elif status == "completed" and result.get("status") in {
                    "no_data",
                    "year_not_in_dropdown",
                }:
                    print(f"VERDICT: portal reached AIS but status={result.get('status')}")
                else:
                    print("VERDICT: AIS download did not succeed")
                return
        await asyncio.sleep(POLL_SECONDS)
        elapsed += POLL_SECONDS

    raise SystemExit(f"Timed out after {TIMEOUT_SECONDS}s waiting for job {job_id}")


if __name__ == "__main__":
    asyncio.run(main())
