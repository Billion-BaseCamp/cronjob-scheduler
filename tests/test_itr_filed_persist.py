"""Parse persist marks failure without raising, and isolates DB writes."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from app.portal.itr_filed_status import PARSE_FAILED, PARSE_READY, parse_filed_itr_year


class _Nested:
    def __init__(self) -> None:
        self.entered = False
        self.rolled_back = False

    async def __aenter__(self):
        self.entered = True
        return self

    async def __aexit__(self, exc_type, exc, tb):
        self.rolled_back = exc_type is not None
        return False


def _session() -> tuple[AsyncMock, _Nested]:
    db = AsyncMock()
    nested = _Nested()
    db.begin_nested = lambda: nested
    return db, nested


def _year_row():
    return SimpleNamespace(
        id=uuid4(),
        status="downloaded",
        s3_key="portal-automation/json/x/2026-27/itr.json",
        assessment_year="2026-27",
        parse_status="pending",
        parsed_at=None,
    )


def test_parse_year_marks_failed_when_file_cannot_be_read(monkeypatch) -> None:
    row = _year_row()
    monkeypatch.setattr(
        "app.portal.itr_filed_status.year_row",
        AsyncMock(return_value=row),
    )
    db, nested = _session()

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
    assert nested.entered is False


def test_parse_year_rolls_back_persist_and_keeps_failed_status(monkeypatch) -> None:
    row = _year_row()
    monkeypatch.setattr(
        "app.portal.itr_filed_status.year_row",
        AsyncMock(return_value=row),
    )
    monkeypatch.setattr(
        "app.portal.itr_filed_status.parse_filed_itr_bytes",
        lambda *args, **kwargs: SimpleNamespace(file_format="json"),
    )
    monkeypatch.setattr(
        "app.portal.itr_filed_status._store_parsed",
        AsyncMock(side_effect=TypeError("unknown column")),
    )
    db, nested = _session()

    status = asyncio.run(
        parse_filed_itr_year(
            db,
            client_id=uuid4(),
            assessment_year="2026-27",
            payload=b"{}",
        )
    )
    assert status == PARSE_FAILED
    assert row.parse_status == PARSE_FAILED
    assert nested.entered is True
    assert nested.rolled_back is True


def test_parse_year_sets_ready_after_savepoint(monkeypatch) -> None:
    row = _year_row()
    monkeypatch.setattr(
        "app.portal.itr_filed_status.year_row",
        AsyncMock(return_value=row),
    )
    monkeypatch.setattr(
        "app.portal.itr_filed_status.parse_filed_itr_bytes",
        lambda *args, **kwargs: SimpleNamespace(file_format="json"),
    )
    monkeypatch.setattr(
        "app.portal.itr_filed_status._store_parsed",
        AsyncMock(),
    )
    db, nested = _session()

    status = asyncio.run(
        parse_filed_itr_year(
            db,
            client_id=uuid4(),
            assessment_year="2026-27",
            payload=b"{}",
        )
    )
    assert status == PARSE_READY
    assert row.parse_status == PARSE_READY
    assert nested.entered is True
    assert nested.rolled_back is False
