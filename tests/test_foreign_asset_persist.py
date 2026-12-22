"""Parse persist marks failure without raising."""

from __future__ import annotations

import asyncio
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from app.portal.foreign_asset_status import PARSE_FAILED, parse_foreign_asset_year


def test_parse_year_marks_failed_when_pdf_cannot_be_read(monkeypatch) -> None:
    row = SimpleNamespace(
        id=uuid4(),
        status="downloaded",
        s3_key="portal-automation/foreign-assets/x/CY-2025.pdf",
        pan=None,
        parse_status="pending",
        parsed_at=None,
        assessee_name=None,
    )
    monkeypatch.setattr(
        "app.portal.foreign_asset_status.year_row",
        AsyncMock(return_value=row),
    )
    monkeypatch.setattr(
        "app.portal.foreign_asset_status.delete_foreign_asset_rows",
        AsyncMock(),
    )
    db = AsyncMock()

    status = asyncio.run(
        parse_foreign_asset_year(
            db,
            client_id=uuid4(),
            calendar_year=2025,
            pan="AAAAA1234A",
            born_on=date(1991, 1, 21),
            pdf_bytes=b"not-a-pdf",
        )
    )
    assert status == PARSE_FAILED
    assert row.parse_status == PARSE_FAILED
