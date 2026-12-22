"""Read one Foreign Assets Information PDF into header identity and TSN rows.

The PDF is the CRS/FATCA calendar-year report, not ITR Schedule FA.
``-`` becomes NULL. ``0.00`` stays zero. A TSN split across pages is stitched
back together, including a leftover institution name on the next page.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from io import BytesIO
from typing import Any

_PAN = re.compile(r"\b([A-Z]{5}[0-9]{4}[A-Z])\b")
_YEAR = re.compile(r"Calendar Year\s+(\d{4})", re.I)
_COUNTRY = re.compile(r"^\s*\d+\)\s+(.+?)\s*$")
_TSN = re.compile(r"^\d{10,}$")
_INR = re.compile(r"^in indian rupees", re.I)
_BALANCE = re.compile(r"^account balance", re.I)
_BALANCE_CCY = re.compile(r"account balance\s*\(\s*in\s+([A-Za-z]{3})\s*\)", re.I)
_HEADER = re.compile(r"^tsn$", re.I)
_CURRENCY = re.compile(r"^[A-Z]{3}$")
_DASHES = str.maketrans({"–": "-", "—": "-", "−": "-", "‒": "-"})
_TSN_MAX = 32
_COUNTRY_MAX = 55
_INSTITUTION_MAX = 255
_ACCOUNT_MAX = 64
_NAME_MAX = 125


class ForeignAssetParseError(Exception):
    """The PDF opened, but the FAI tables could not be read."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass
class ParsedForeignAssetRow:
    tsn: str
    country_name: str | None
    institution_name: str | None
    account_number: str | None
    currency_code: str | None
    dividend_fc: Decimal | None = None
    interest_fc: Decimal | None = None
    gross_proceeds_fc: Decimal | None = None
    other_payments_fc: Decimal | None = None
    dividend_inr: Decimal | None = None
    interest_inr: Decimal | None = None
    gross_proceeds_inr: Decimal | None = None
    other_payments_inr: Decimal | None = None
    account_balance_fc: Decimal | None = None


@dataclass
class ParsedForeignAssetPdf:
    pan: str | None
    assessee_name: str | None
    calendar_year: int | None
    rows: list[ParsedForeignAssetRow] = field(default_factory=list)


def _cell(value: Any) -> str:
    if value is None:
        return ""
    return str(value).replace("\xa0", " ").translate(_DASHES).strip()


def _join_name(value: str) -> str:
    return " ".join(value.replace("\n", " ").split())


def _join_account(value: str) -> str:
    return "".join(value.split())


def parse_money(raw: Any) -> Decimal | None:
    text = _cell(raw)
    if not text or text == "-":
        return None
    try:
        return Decimal(text.replace(",", "")).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError) as exc:
        raise ForeignAssetParseError(f"Could not read amount {text!r}.") from exc


def parse_currency(raw: Any) -> str | None:
    text = _cell(raw).upper()
    if not text or text == "-":
        return None
    if _CURRENCY.match(text):
        return text
    raise ForeignAssetParseError(f"Could not read currency {text!r}.")


def _is_header(row: list[Any]) -> bool:
    first = _cell(row[0] if row else "")
    if _HEADER.match(first):
        return True
    if first:
        return False
    joined = " ".join(_cell(cell).lower() for cell in row)
    return any(
        token in joined
        for token in (
            "reporting",
            "entity name",
            "dividend",
            "interest",
            "gross proceeds",
            "any other payments",
        )
    )


def _is_inr(row: list[Any]) -> bool:
    return bool(_INR.match(_cell(row[0] if row else "")))


def _is_balance(row: list[Any]) -> bool:
    return bool(_BALANCE.match(_cell(row[0] if row else "")))


def _is_tsn(row: list[Any]) -> bool:
    return bool(_TSN.match(_cell(row[0] if row else "")))


def _is_continuation(row: list[Any]) -> bool:
    first = _cell(row[0] if row else "")
    if first or _is_inr(row) or _is_balance(row) or _is_header(row):
        return False
    return any(_cell(cell) for cell in row[1:])


def _clip(value: str | None, limit: int, label: str) -> str | None:
    """Keep the row. A long PDF label must not fail the whole year."""
    if value is None:
        return None
    if len(value) > limit:
        return value[:limit]
    return value


def _balance_currency(label: str) -> str | None:
    match = _BALANCE_CCY.search(label or "")
    if match is None:
        return None
    code = match.group(1).upper()
    return code if _CURRENCY.match(code) else None


def _identity(text: str) -> tuple[str | None, str | None, int | None]:
    pan = None
    name = None
    year = None
    year_match = _YEAR.search(text)
    if year_match:
        year = int(year_match.group(1))
    lines = [" ".join(line.split()) for line in text.splitlines()]
    for index, line in enumerate(lines):
        match = _PAN.search(line)
        if match is None:
            continue
        pan = match.group(1)
        rest = re.sub(r"\s+\d{4}$", "", line[match.end() :].strip()).strip()
        if rest:
            name = rest
        elif index + 1 < len(lines):
            nxt = lines[index + 1]
            if nxt and _PAN.search(nxt) is None:
                name = re.sub(r"\s+\d{4}$", "", nxt).strip() or None
        break
    if year is None and pan:
        for line in lines:
            if pan not in line:
                continue
            tail = line.split()[-1]
            if tail.isdigit() and len(tail) == 4:
                year = int(tail)
                break
    return pan, name, year


def _money_quad(
    row: list[Any],
) -> tuple[Decimal | None, Decimal | None, Decimal | None, Decimal | None]:
    cells = list(row) + [None] * 8
    return (
        parse_money(cells[4]),
        parse_money(cells[5]),
        parse_money(cells[6]),
        parse_money(cells[7]),
    )


def parse_foreign_asset_tables(pages: list[dict[str, Any]]) -> ParsedForeignAssetPdf:
    """Turn extracted page text and tables into TSN rows."""
    pan = name = None
    year = None
    country = None
    flat: list[tuple[str | None, list[Any]]] = []
    for page in pages:
        text = page.get("text") or ""
        page_pan, page_name, page_year = _identity(text)
        pan = pan or page_pan
        name = name or page_name
        year = year or page_year
        for line in text.splitlines():
            match = _COUNTRY.match(line)
            if match:
                country = " ".join(match.group(1).split())
        for table in page.get("tables") or []:
            if not table or len(table[0] or []) < 8:
                continue
            for row in table:
                if not row or _is_header(row):
                    continue
                if not any(_cell(cell) for cell in row):
                    continue
                flat.append((country, row))

    rows: list[ParsedForeignAssetRow] = []
    seen: set[str] = set()
    index = 0
    while index < len(flat):
        country_name, row = flat[index]
        if _is_continuation(row) and rows:
            extra = _join_name(_cell(row[1] if len(row) > 1 else ""))
            if extra:
                current = rows[-1].institution_name or ""
                rows[-1].institution_name = _clip(
                    _join_name(f"{current} {extra}"),
                    _INSTITUTION_MAX,
                    "Institution name",
                )
            index += 1
            continue
        if _is_balance(row) and rows and rows[-1].account_balance_fc is None:
            rows[-1].account_balance_fc = parse_money(row[4] if len(row) > 4 else None)
            if rows[-1].currency_code is None:
                rows[-1].currency_code = _balance_currency(_cell(row[0] if row else ""))
            index += 1
            continue
        if _is_inr(row) and rows:
            dividend, interest, proceeds, other = _money_quad(row)
            rows[-1].dividend_inr = dividend
            rows[-1].interest_inr = interest
            rows[-1].gross_proceeds_inr = proceeds
            rows[-1].other_payments_inr = other
            index += 1
            continue
        if not _is_tsn(row):
            raise ForeignAssetParseError("The PDF table had a row that is not a TSN block.")
        cells = list(row) + [None] * 8
        tsn = _clip(_cell(cells[0]), _TSN_MAX, "TSN") or ""
        if tsn in seen:
            raise ForeignAssetParseError(f"TSN {tsn} appears more than once.")
        seen.add(tsn)
        rows.append(
            ParsedForeignAssetRow(
                tsn=tsn,
                country_name=_clip(country_name, _COUNTRY_MAX, "Country"),
                institution_name=_clip(
                    _join_name(_cell(cells[1])) or None,
                    _INSTITUTION_MAX,
                    "Institution name",
                ),
                account_number=_clip(
                    _join_account(_cell(cells[2])) or None,
                    _ACCOUNT_MAX,
                    "Account number",
                ),
                currency_code=parse_currency(cells[3]),
                dividend_fc=parse_money(cells[4]),
                interest_fc=parse_money(cells[5]),
                gross_proceeds_fc=parse_money(cells[6]),
                other_payments_fc=parse_money(cells[7]),
            )
        )
        index += 1
    if not rows:
        rows = _rows_from_text(pages)
    if not rows:
        raise ForeignAssetParseError("No TSN rows were found in the PDF.")
    return ParsedForeignAssetPdf(
        pan=pan,
        assessee_name=_clip(name, _NAME_MAX, "Assessee name") if name else None,
        calendar_year=year,
        rows=rows,
    )


_TEXT_TSN = re.compile(
    r"^(\d{10,})\s+(.+?)\s+(\S+)\s+([A-Z]{3}|-)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s*$"
)
_TEXT_INR = re.compile(
    r"^In Indian Rupees \(INR\)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s*$",
    re.I,
)
_TEXT_BAL = re.compile(
    r"^Account Balance \(In ([A-Za-z]{3})\)\s+(\S+)\s*$",
    re.I,
)


def _rows_from_text(pages: list[dict[str, Any]]) -> list[ParsedForeignAssetRow]:
    """Fallback when pdfplumber finds no usable 8-column table."""
    country = None
    rows: list[ParsedForeignAssetRow] = []
    pending_name: list[str] = []
    for page in pages:
        for raw in (page.get("text") or "").splitlines():
            line = " ".join(_cell(raw).split())
            if not line:
                continue
            match = _COUNTRY.match(line)
            if match:
                country = " ".join(match.group(1).split())
                pending_name = []
                continue
            tsn_match = _TEXT_TSN.match(line)
            if tsn_match:
                pending_name = []
                rows.append(
                    ParsedForeignAssetRow(
                        tsn=_clip(tsn_match.group(1), _TSN_MAX, "TSN") or "",
                        country_name=_clip(country, _COUNTRY_MAX, "Country"),
                        institution_name=_clip(
                            tsn_match.group(2), _INSTITUTION_MAX, "Institution name"
                        ),
                        account_number=_clip(
                            tsn_match.group(3), _ACCOUNT_MAX, "Account number"
                        ),
                        currency_code=parse_currency(tsn_match.group(4)),
                        dividend_fc=parse_money(tsn_match.group(5)),
                        interest_fc=parse_money(tsn_match.group(6)),
                        gross_proceeds_fc=parse_money(tsn_match.group(7)),
                        other_payments_fc=parse_money(tsn_match.group(8)),
                    )
                )
                continue
            inr_match = _TEXT_INR.match(line)
            if inr_match and rows:
                if pending_name:
                    rows[-1].institution_name = _clip(
                        _join_name(
                            f"{rows[-1].institution_name or ''} {' '.join(pending_name)}"
                        ),
                        _INSTITUTION_MAX,
                        "Institution name",
                    )
                    pending_name = []
                rows[-1].dividend_inr = parse_money(inr_match.group(1))
                rows[-1].interest_inr = parse_money(inr_match.group(2))
                rows[-1].gross_proceeds_inr = parse_money(inr_match.group(3))
                rows[-1].other_payments_inr = parse_money(inr_match.group(4))
                continue
            bal_match = _TEXT_BAL.match(line)
            if bal_match and rows:
                rows[-1].account_balance_fc = parse_money(bal_match.group(2))
                if rows[-1].currency_code is None:
                    rows[-1].currency_code = bal_match.group(1).upper()
                pending_name = []
                continue
            if rows and rows[-1].dividend_inr is None and not line.lower().startswith("note"):
                if not _HEADER.match(line.split()[0] if line.split() else ""):
                    pending_name.append(line)
    return rows


def parse_foreign_asset_pdf(pdf_bytes: bytes, password: str) -> ParsedForeignAssetPdf:
    """Decrypt and parse one password-protected FAI PDF."""
    if not pdf_bytes:
        raise ForeignAssetParseError("The PDF is empty.")
    try:
        import pdfplumber
    except ImportError as exc:
        raise ForeignAssetParseError("PDF parser is not installed.") from exc
    pages: list[dict[str, Any]] = []
    try:
        with pdfplumber.open(BytesIO(pdf_bytes), password=password or "") as pdf:
            for page in pdf.pages:
                pages.append(
                    {
                        "text": page.extract_text() or "",
                        "tables": page.extract_tables() or [],
                    }
                )
    except ForeignAssetParseError:
        raise
    except Exception as exc:
        raise ForeignAssetParseError("Could not open the foreign-assets PDF.") from exc
    return parse_foreign_asset_tables(pages)
