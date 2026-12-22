"""FAI PDF table rules: dashes, page splits, pipes, and wrapped accounts."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.portal.foreign_asset_parse import (
    ForeignAssetParseError,
    parse_foreign_asset_tables,
    parse_money,
)


def test_dash_is_null_and_zero_stays_zero() -> None:
    assert parse_money("-") is None
    assert parse_money("–") is None
    assert parse_money("0.00") == Decimal("0.00")
    assert parse_money("1,170.14") == Decimal("1170.14")


def _header() -> list[list[str]]:
    return [
        ["TSN", "Financial Institution", "Bank Account Number", "Currency", "A", "B", "C", "D"],
        ["", "Name (Reporting Entity Name)", "", "", "Dividend", "Interest", "Gross Proceeds", "Any Other Payments"],
    ]


def test_single_page_row_keeps_pipe_in_institution() -> None:
    pages = [
        {
            "text": (
                "Foreign Assets Information Calendar Year 2024\n"
                "Permanent Account Number (PAN) Name of Assessee\n"
                "AAAAA1234A TEST ASSESSEE\n"
                "1) UNITED STATES\n"
            ),
            "tables": [
                _header()
                + [
                    [
                        "490240000215173",
                        "MORGAN STANLEY CAPITAL\nMANAGEMENT, LLC.|MORGAN\nSTANLEY SMITH BARNEY, LLC.",
                        "123842886651",
                        "USD",
                        "3766.00",
                        "0.00",
                        "0.00",
                        "0.00",
                    ],
                    ["In Indian Rupees (INR)", None, None, None, "322295.93", "0.00", "0.00", "0.00"],
                    ["Account Balance (In USD)", None, None, None, "0.00", None, None, None],
                ]
            ],
        }
    ]
    parsed = parse_foreign_asset_tables(pages)
    assert parsed.pan == "AAAAA1234A"
    assert parsed.assessee_name == "TEST ASSESSEE"
    assert parsed.calendar_year == 2024
    assert len(parsed.rows) == 1
    row = parsed.rows[0]
    assert row.institution_name == (
        "MORGAN STANLEY CAPITAL MANAGEMENT, LLC.|MORGAN STANLEY SMITH BARNEY, LLC."
    )
    assert row.dividend_fc == Decimal("3766.00")
    assert row.interest_fc == Decimal("0.00")
    assert row.account_balance_fc == Decimal("0.00")


def test_page_split_stitches_institution_inr_and_balance() -> None:
    pages = [
        {
            "text": "Calendar Year 2025\nAAAAA1234A TEST NAME 2025\n1) SINGAPORE\n",
            "tables": [
                _header()
                + [
                    [
                        "490250000062349",
                        "HSBC Bank",
                        "058-687013-085SGD",
                        "-",
                        "-",
                        "-",
                        "-",
                        "-",
                    ]
                ]
            ],
        },
        {
            "text": "PAN Name Calendar Year\nAAAAA1234A TEST NAME 2025\n",
            "tables": [
                _header()
                + [
                    ["", "(Singapore) Limited", "", "", "", "", "", ""],
                    ["In Indian Rupees (INR)", None, None, None, "-", "-", "-", "-"],
                    ["Account Balance (In SGD)", None, None, None, "0.00", None, None, None],
                ]
            ],
        },
    ]
    parsed = parse_foreign_asset_tables(pages)
    assert len(parsed.rows) == 1
    row = parsed.rows[0]
    assert row.institution_name == "HSBC Bank (Singapore) Limited"
    assert row.currency_code == "SGD"
    assert row.dividend_fc is None
    assert row.interest_inr is None
    assert row.account_balance_fc == Decimal("0.00")
    assert row.country_name == "SINGAPORE"


def test_wrapped_account_number_joins_without_spaces() -> None:
    pages = [
        {
            "text": "Calendar Year 2025\nAAAAA1234A NAME\n1) SINGAPORE\n",
            "tables": [
                _header()
                + [
                    [
                        "490250000241283",
                        "ASIA WEALTH\nPLATFORM PTE. LTD.",
                        "319a7519-1f07-440b-\na0ed-e32bc877213c",
                        "USD",
                        "260.13",
                        "0.00",
                        "59417.52",
                        "-",
                    ],
                    ["In Indian Rupees (INR)", None, None, None, "23375.87", "0.00", "5339392.43", "-"],
                    ["Account Balance (In USD)", None, None, None, "0.00", None, None, None],
                ]
            ],
        }
    ]
    row = parse_foreign_asset_tables(pages).rows[0]
    assert row.account_number == "319a7519-1f07-440b-a0ed-e32bc877213c"
    assert row.institution_name == "ASIA WEALTH PLATFORM PTE. LTD."
    assert row.other_payments_fc is None
    assert row.other_payments_inr is None


def test_dash_currency_takes_code_from_account_balance() -> None:
    pages = [
        {
            "text": (
                "Calendar Year 2024\nAAAAA1234A NAME\n"
                "1) UNITED KINGDOM OF GREAT BRITAIN AND NORTHERN IRELAND\n"
            ),
            "tables": [
                _header()
                + [
                    [
                        "490240001817922",
                        "National Westminster\nBank Plc",
                        "19970701:606040:GBP:51005425",
                        "-",
                        "–",
                        "-",
                        "-",
                        "-",
                    ],
                    ["In Indian Rupees (INR)", None, None, None, "-", "-", "-", "-"],
                    ["Account Balance (In GBP)", None, None, None, "31921.61", None, None, None],
                ]
            ],
        }
    ]
    row = parse_foreign_asset_tables(pages).rows[0]
    assert row.country_name == "UNITED KINGDOM OF GREAT BRITAIN AND NORTHERN IRELAND"
    assert row.currency_code == "GBP"
    assert row.account_number == "19970701:606040:GBP:51005425"
    assert row.dividend_fc is None
    assert row.account_balance_fc == Decimal("31921.61")


def test_text_fallback_when_tables_are_missing() -> None:
    pages = [
        {
            "text": (
                "Foreign Assets Information Calendar Year 2025\n"
                "AAAAA1234A TEST NAME\n"
                "1) UNITED STATES\n"
                "490250002496014 MORGAN STANLEY 37488793445 USD 13180.00 - - -\n"
                "MANAGEMENT, LLC.|OTHER BANK\n"
                "In Indian Rupees (INR) 1184384.54 - - -\n"
                "Account Balance (In USD) 0.00\n"
            ),
            "tables": [],
        }
    ]
    parsed = parse_foreign_asset_tables(pages)
    assert len(parsed.rows) == 1
    row = parsed.rows[0]
    assert row.tsn == "490250002496014"
    assert row.institution_name == "MORGAN STANLEY MANAGEMENT, LLC.|OTHER BANK"
    assert row.dividend_fc == Decimal("13180.00")
    assert row.interest_fc is None
    assert row.dividend_inr == Decimal("1184384.54")
    assert row.account_balance_fc == Decimal("0.00")
    assert row.currency_code == "USD"


def test_wrapped_header_second_line_is_skipped() -> None:
    pages = [
        {
            "text": (
                "Foreign Assets Information Calendar Year 2023\n"
                "AAAAA1234A TEST ASSESSEE\n"
                "1) UNITED STATES\n"
            ),
            "tables": [
                [
                    [
                        "TSN",
                        "Financial Institution Name (Reporting",
                        "Bank Account",
                        "Currency in which Income /",
                        "A",
                        "B",
                        "C",
                        "D",
                    ],
                    [
                        "",
                        "Entity Name)",
                        "Number",
                        "Payments are reported / (Column A, B, C and D)",
                        "Dividend",
                        "Interest",
                        "Gross / Proceeds",
                        "Any Other / Payments",
                    ],
                    [
                        "490230000052911",
                        "MORGAN STANLEY CAPITAL\nMANAGEMENT LLC|E TRADE\nSECURITIES LLC",
                        "60867640",
                        "USD",
                        "0.00",
                        "5.00",
                        "0.00",
                        "0.00",
                    ],
                    ["In Indian Rupees (INR)", None, None, None, "0.00", "412.50", "0.00", "0.00"],
                    ["Account Balance (In USD)", None, None, None, "10.00", None, None, None],
                ]
            ],
        }
    ]
    parsed = parse_foreign_asset_tables(pages)
    assert parsed.calendar_year == 2023
    assert len(parsed.rows) == 1
    row = parsed.rows[0]
    assert row.tsn == "490230000052911"
    assert row.institution_name == (
        "MORGAN STANLEY CAPITAL MANAGEMENT LLC|E TRADE SECURITIES LLC"
    )
    assert row.interest_fc == Decimal("5.00")
    assert row.account_balance_fc == Decimal("10.00")


def test_empty_tables_and_text_fail() -> None:
    with pytest.raises(ForeignAssetParseError):
        parse_foreign_asset_tables([{"text": "Calendar Year 2025", "tables": []}])
