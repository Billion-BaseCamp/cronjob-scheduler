"""client_notices upsert SQL. No database and no installed nucleus."""

from __future__ import annotations

import asyncio
import sys
import types
from datetime import datetime, timezone
from uuid import uuid4

import pytest

pytest.importorskip("sqlalchemy")

from sqlalchemy import DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import UUID as SQLUUID


class _Base(DeclarativeBase):
    pass


class _ClientNotice(_Base):
    __tablename__ = "client_notices"
    __table_args__ = (
        UniqueConstraint("client_id", "source", name="uq_client_notices_client_source"),
    )

    id: Mapped[object] = mapped_column(SQLUUID(as_uuid=True), primary_key=True)
    client_id: Mapped[object] = mapped_column(SQLUUID(as_uuid=True))
    source: Mapped[str] = mapped_column(String(32))
    notices: Mapped[list] = mapped_column(JSONB)
    notice_count: Mapped[int] = mapped_column(Integer)
    action_required_count: Mapped[int] = mapped_column(Integer)
    emailed_once_dins: Mapped[list] = mapped_column(JSONB)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    job_id: Mapped[object] = mapped_column(SQLUUID(as_uuid=True))
    last_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str] = mapped_column(String(64))
    last_error_message: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


@pytest.fixture(autouse=True)
def _client_notice_model(monkeypatch):
    """Point the lazy import at a local table; restored after each test."""
    try:
        import nucleus.models  # noqa: F401  load the real package before stubbing
    except Exception:
        pass
    module = types.ModuleType("nucleus.models.portal_automation.client_notice")
    module.ClientNotice = _ClientNotice
    monkeypatch.setitem(sys.modules, module.__name__, module)
    yield


from app.portal import notice_snapshot  # noqa: E402
from app.portal.notice_snapshot import save_notice_snapshot  # noqa: E402


class _Capture:
    def __init__(self) -> None:
        self.stmt = None

    async def execute(self, stmt) -> None:
        self.stmt = stmt


def _sql(stmt) -> str:
    return str(stmt.compile(dialect=postgresql.dialect()))


def test_success_upsert_guards_with_conflict_where() -> None:
    db = _Capture()
    asyncio.run(
        save_notice_snapshot(
            db,
            client_id=uuid4(),
            source="e_proceedings",
            job_id=uuid4(),
            notices=[{"din": "1"}],
            error_code=None,
            error_message=None,
            fetched_at=datetime(2026, 10, 3, tzinfo=timezone.utc),
        )
    )
    sql = _sql(db.stmt)
    assert "ON CONFLICT ON CONSTRAINT uq_client_notices_client_source" in sql
    assert "WHERE client_notices.fetched_at IS NULL OR client_notices.fetched_at <" in sql
    conflict = sql.split("ON CONFLICT", 1)[1]
    assert "emailed_once_dins" not in conflict


def test_failure_upsert_always_updates_the_attempt() -> None:
    db = _Capture()
    asyncio.run(
        save_notice_snapshot(
            db,
            client_id=uuid4(),
            source="outstanding_demand",
            job_id=uuid4(),
            notices=None,
            error_code="INVALID_PASSWORD",
            error_message="bad password",
            fetched_at=datetime(2026, 10, 3, tzinfo=timezone.utc),
        )
    )
    sql = _sql(db.stmt)
    assert "ON CONFLICT ON CONSTRAINT uq_client_notices_client_source" in sql
    assert "WHERE" not in sql
    conflict = sql.split("ON CONFLICT", 1)[1]
    assert "emailed_once_dins" not in conflict


@pytest.fixture
def recent_keys(monkeypatch) -> set[str]:
    keys: set[str] = set()

    async def recently_alerted(db, job):
        return keys

    async def sync_watchlist(db, job, source, *, notices, error_code, open_count=None):
        return None

    monkeypatch.setattr(notice_snapshot, "_recently_alerted", recently_alerted)
    monkeypatch.setattr(notice_snapshot, "sync_watchlist", sync_watchlist)
    return keys


@pytest.fixture
def bodies() -> list[str]:
    return []


@pytest.fixture
def emailed_once(monkeypatch) -> dict:
    store = {"dins": set(), "loads": 0, "saved": []}

    async def load(db, client_id, source):
        store["loads"] += 1
        return set(store["dins"])

    async def remember(db, client_id, source, dins):
        store["saved"].extend(str(din) for din in dins)
        store["dins"].update(str(din) for din in dins)

    monkeypatch.setattr(notice_snapshot, "_load_emailed_once_dins", load)
    monkeypatch.setattr(notice_snapshot, "_remember_emailed_once_dins", remember)
    return store


@pytest.fixture
def sent(monkeypatch, recent_keys, bodies, emailed_once) -> list[str]:
    subjects: list[str] = []

    async def advisor_email(db, client):
        return "advisor@example.com", "Priya"

    async def send(to_email, subject, text, html):
        subjects.append(subject)
        bodies.append(text)
        return True

    monkeypatch.setattr(notice_snapshot, "_advisor_email", advisor_email)
    monkeypatch.setattr(notice_snapshot, "_send", send)
    return subjects


def _job(status: str, requested_by: str = "cron"):
    return types.SimpleNamespace(
        id=uuid4(),
        client_id=uuid4(),
        workflow="CHECK_E_PROCEEDINGS_NOTICES",
        status=status,
        requested_by_sub=requested_by,
        started_at=datetime(2026, 10, 3, tzinfo=timezone.utc),
        result={},
    )


_CLIENT = types.SimpleNamespace(first_name="Rahul", last_name="Sharma", pan_number="ABCDE1234F")
_PENDING = [
    {
        "source": "e_proceedings",
        "has_submit_response": True,
        "response_due_date": "2026-10-20",
        "din": "1",
    }
]


def test_pending_notices_send_the_action_required_email(sent, emailed_once) -> None:
    job = _job("completed")
    asyncio.run(
        notice_snapshot.record_notice_outcome(
            _Capture(), job, _CLIENT, "e_proceedings", notices=_PENDING
        )
    )
    assert len(sent) == 1
    assert sent[0].startswith("Action required: Rahul Sharma")
    assert "alert_emailed_at" in job.result
    assert emailed_once["loads"] == 0


@pytest.mark.parametrize(
    "status, code",
    [
        ("failed", "INVALID_PASSWORD"),
        ("waiting_for_password", "MISSING_PASSWORD"),
        ("waiting_for_otp", "OTP_REQUIRED"),
        ("failed", "DUAL_LOGIN"),
        ("failed", "VAULT_HIGHER_SECURITY"),
        ("failed", "UI_DRIFT"),
    ],
)
def test_login_and_technical_failures_send_no_email(sent, status, code) -> None:
    asyncio.run(
        notice_snapshot.record_notice_outcome(
            _Capture(), _job(status), _CLIENT, "e_proceedings",
            error_code=code, error_message="x",
        )
    )
    assert sent == []


def test_no_email_without_pending_notices_or_for_silent_runs(sent) -> None:
    done = [{"source": "e_proceedings", "has_submit_response": False, "din": "2"}]
    asyncio.run(
        notice_snapshot.record_notice_outcome(
            _Capture(), _job("completed"), _CLIENT, "e_proceedings", notices=done
        )
    )
    asyncio.run(
        notice_snapshot.record_notice_outcome(
            _Capture(), _job("completed", "cron-silent"), _CLIENT, "e_proceedings",
            notices=_PENDING,
        )
    )
    assert sent == []


def test_check_started_by_a_person_is_emailed(sent, bodies) -> None:
    job = _job("completed", "8f0c2f4e-advisor-sub")
    asyncio.run(
        notice_snapshot.record_notice_outcome(
            _Capture(), job, _CLIENT, "e_proceedings", notices=_PENDING
        )
    )
    assert len(sent) == 1
    assert "An Income Tax portal check for Rahul Sharma" in bodies[0]
    assert "weekly" not in bodies[0]
    assert job.result["alert_keys"] == ["1"]


def test_scheduled_email_names_the_cadence(sent, bodies) -> None:
    asyncio.run(
        notice_snapshot.record_notice_outcome(
            _Capture(), _job("completed"), _CLIENT, "e_proceedings", notices=_PENDING
        )
    )
    assert "The weekly Income Tax portal check" in bodies[0]


def test_same_notices_are_not_emailed_twice_in_a_day(sent, recent_keys) -> None:
    recent_keys.add("1")
    job = _job("completed", "8f0c2f4e-advisor-sub")
    asyncio.run(
        notice_snapshot.record_notice_outcome(
            _Capture(), job, _CLIENT, "e_proceedings", notices=_PENDING
        )
    )
    assert sent == []
    assert job.result["alert_error"] == "already emailed recently"


def test_a_new_notice_is_emailed_even_after_a_recent_email(sent, recent_keys) -> None:
    recent_keys.add("1")
    notices = _PENDING + [
        {
            "source": "e_proceedings",
            "has_submit_response": True,
            "response_due_date": "2026-10-25",
            "din": "9",
        }
    ]
    asyncio.run(
        notice_snapshot.record_notice_outcome(
            _Capture(), _job("completed"), _CLIENT, "e_proceedings", notices=notices
        )
    )
    assert len(sent) == 1


_PENDING_DEMAND = [
    {
        "source": "outstanding_demand",
        "is_extinguished": False,
        "actions": {"submit_response": True},
        "din": "D1",
    }
]


def test_scheduled_outstanding_demand_waits_for_the_rm_report(sent) -> None:
    job = _job("completed")
    asyncio.run(
        notice_snapshot.record_notice_outcome(
            _Capture(), job, _CLIENT, "outstanding_demand", notices=_PENDING_DEMAND
        )
    )
    assert sent == []
    assert "alert_emailed_at" not in job.result


def _once_notice(section: str, din: str, ay: str = "2026-27") -> dict:
    return {
        "source": "e_proceedings",
        "notice_section": section,
        "assessment_year": ay,
        "has_submit_response": True,
        "response_due_date": "2026-10-20",
        "din": din,
    }


def test_first_139_9_email_saves_the_din(sent, emailed_once, bodies) -> None:
    notices = [_once_notice("139(9)", "111"), _once_notice("142(1)", "222")]
    asyncio.run(
        notice_snapshot.record_notice_outcome(
            _Capture(), _job("completed"), _CLIENT, "e_proceedings", notices=notices
        )
    )
    assert len(sent) == 1
    assert emailed_once["loads"] == 1
    assert emailed_once["saved"] == ["111"]
    assert "111" in bodies[0]
    assert "222" in bodies[0]


def test_second_check_emails_other_notices_without_the_139_9(sent, emailed_once, bodies) -> None:
    emailed_once["dins"].add("111")
    notices = [_once_notice("139(9)", "111"), _once_notice("142(1)", "222")]
    job = _job("completed")
    asyncio.run(
        notice_snapshot.record_notice_outcome(
            _Capture(), job, _CLIENT, "e_proceedings", notices=notices
        )
    )
    assert len(sent) == 1
    assert "111" not in bodies[0]
    assert "222" in bodies[0]
    assert job.result["alert_keys"] == ["222"]


def test_only_an_already_emailed_139_9_sends_no_email(sent, emailed_once) -> None:
    emailed_once["dins"].add("111")
    job = _job("completed")
    asyncio.run(
        notice_snapshot.record_notice_outcome(
            _Capture(), job, _CLIENT, "e_proceedings", notices=[_once_notice("139(9)", "111")]
        )
    )
    assert sent == []
    assert job.result["alert_error"] == "once-only notices already emailed"


def test_failed_send_does_not_save_once_only_dins(monkeypatch, recent_keys, emailed_once) -> None:
    async def advisor_email(db, client):
        return "advisor@example.com", "Priya"

    async def send(to_email, subject, text, html):
        return False

    monkeypatch.setattr(notice_snapshot, "_advisor_email", advisor_email)
    monkeypatch.setattr(notice_snapshot, "_send", send)
    job = _job("completed")
    asyncio.run(
        notice_snapshot.record_notice_outcome(
            _Capture(), job, _CLIENT, "e_proceedings", notices=[_once_notice("139(9)", "111")]
        )
    )
    assert emailed_once["saved"] == []
    assert job.result["alert_error"] == "email not sent"


def test_hand_run_outstanding_demand_is_still_emailed_per_client(sent) -> None:
    job = _job("completed", "8f0c2f4e-advisor-sub")
    asyncio.run(
        notice_snapshot.record_notice_outcome(
            _Capture(), job, _CLIENT, "outstanding_demand", notices=_PENDING_DEMAND
        )
    )
    assert len(sent) == 1
    assert sent[0].startswith("Action required: Rahul Sharma")
