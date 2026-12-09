"""Run DOWNLOAD_26AS_TXT for AXMPS4111M inline (no queue — avoids remote workers).

  PYTHONPATH=. ./venv/bin/python scripts/local_test_26as_axmps.py
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import select

from app.db.database import AsyncSessionLocal
from app.portal.workflows.download_26as_txt_job import run_download_26as_txt_job
from nucleus.models import Client

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
# Quiet noisy SQL during portal steps.
logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)

PAN = "AXMPS4111M"
TY = "2026-27"
WF = "DOWNLOAD_26AS_TXT"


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

        job = SimpleNamespace(
            id=uuid4(),
            workflow=WF,
            client_id=client.id,
            itr_return_id=None,
            assessment_year=TY,
            result=None,
            current_step=None,
            status="running",
            error_code=None,
            error_message=None,
            worker_id="local-inline-26as",
            completed_at=None,
            started_at=datetime.now(timezone.utc),
        )
        print(f"running inline job_id={job.id} tax_year={TY} workflow={WF}")
        await run_download_26as_txt_job(db, job, workflow=WF)

        result = job.result if isinstance(job.result, dict) else {}
        print("--- final ---")
        print(f"status={job.status}")
        print(f"step={job.current_step}")
        print(f"error_code={job.error_code}")
        print(f"error_message={(job.error_message or '')[:400]}")
        print(json.dumps(result, indent=2, default=str))
        if result.get("status") == "downloaded" or job.error_code in {
            "S3_UPLOAD_FAILED",
            "UPLOAD_RECORD_FAILED",
        }:
            print("VERDICT: portal Form 168 / 26AS TXT download succeeded")
        elif job.status == "completed" and result.get("status") in {
            "no_data",
            "year_not_in_dropdown",
        }:
            print(f"VERDICT: portal reached Form 168 but status={result.get('status')}")
        else:
            print("VERDICT: 26AS download did not succeed")


if __name__ == "__main__":
    asyncio.run(main())
