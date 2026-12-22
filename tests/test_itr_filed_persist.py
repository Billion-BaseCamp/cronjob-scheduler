"""Parse persist marks failure without raising."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from app.portal.itr_filed_status import PARSE_FAILED, parse_filed_itr_year


def test_parse_year_marks_failed_when_file_cannot_be_read(monkeypatch) -> None:
    row = SimpleNamespace(
        id=uuid4(),
        status="downloaded",
        s3_key="portal-automation/json/x/2026-27/itr.json",
        assessment_year="2026-27",
        parse_status="pending",
        parsed_at=None,
    )
    monkeypatch.setattr(
        "app.portal.itr_filed_status.year_row",
        AsyncMock(return_value=row),
    )
    db = AsyncMock()

    status = asyncio.run(
        parse_filed_itr_year(
            db,
            client_id=uuid4(),
            assessment_year="2026-27",
            payload=b"not-itr",
        )
    )
    assert status == PARSE_FAILED
    assert row.parse_status == PARSE_FAILED
