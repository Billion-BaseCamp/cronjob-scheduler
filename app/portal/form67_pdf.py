"""Form 67 PDF key and file check.

One object per client and assessment year:
``portal-automation/form67/{client_id}/{assessment_year}/form67.pdf``.
A later download for the same client and year overwrites that object.
"""

from __future__ import annotations

import re
from uuid import UUID

_AY_RE = re.compile(r"^(\d{4})-(\d{2})$")


def normalize_form67_assessment_year(raw: str | None) -> str:
    """``YYYY-YY`` assessment year. Raises ``ValueError`` when it is not."""
    text = (raw or "").strip()
    if not text or "\\" in text or ".." in text or "/" in text:
        raise ValueError("assessment year is invalid")
    match = _AY_RE.match(text)
    if match is None:
        raise ValueError("assessment year is invalid")
    start = int(match.group(1))
    end_two = int(match.group(2))
    if end_two != (start + 1) % 100:
        raise ValueError("assessment year is invalid")
    return f"{start}-{end_two:02d}"


def form67_pdf_s3_key(client_id: UUID | str, assessment_year: str) -> str:
    ay = normalize_form67_assessment_year(assessment_year)
    return f"portal-automation/form67/{client_id}/{ay}/form67.pdf"


def form67_pdf_filename(assessment_year: str) -> str:
    ay = normalize_form67_assessment_year(assessment_year)
    return f"Form67_{ay}.pdf"


def is_form67_pdf(payload: bytes | None) -> bool:
    return bool(payload) and payload.startswith(b"%PDF")


def form67_years_from_job(job: object) -> list[str]:
    """Years queued on the job. One year still uses ``assessment_year``."""
    result = getattr(job, "result", None)
    years: list[str] = []
    if isinstance(result, dict):
        raw = result.get("assessment_years")
        if isinstance(raw, list):
            for item in raw:
                if not isinstance(item, str):
                    continue
                try:
                    year = normalize_form67_assessment_year(item)
                except ValueError:
                    continue
                if year not in years:
                    years.append(year)
    if years:
        return years
    single = getattr(job, "assessment_year", None)
    return [normalize_form67_assessment_year(single)]
