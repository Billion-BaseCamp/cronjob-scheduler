"""Read one filed ITR JSON or XML into canonical itr_filed facts.

The CBDT schemas in tax-engine name the tags. This parser maps those tags
onto the itr_filed_* columns. JSON starts at AY 2021-22. XML is AY 2020-21
and earlier. Older ITR-4 Sugam XML uses the ITR4S tag. Taxc import is not used.
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

_FORM_KEYS = ("ITR1", "ITR2", "ITR3", "ITR4")
_AY = re.compile(r"^(\d{4})(?:-(\d{2}))?$")
_PAN = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")


class FiledItrParseError(Exception):
    """The file opened, but it is not a filed ITR we can store."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass
class ParsedFiledItr:
    assessment_year: str
    financial_year: str
    itr_type: str
    pan: str | None
    file_format: str
    headline: dict[str, Any]
    salary: list[dict[str, Any]] = field(default_factory=list)
    hp: list[dict[str, Any]] = field(default_factory=list)
    os_interest: list[dict[str, Any]] = field(default_factory=list)
    os_dividends: list[dict[str, Any]] = field(default_factory=list)
    os_other: list[dict[str, Any]] = field(default_factory=list)
    os_dtaa: list[dict[str, Any]] = field(default_factory=list)
    cg: list[dict[str, Any]] = field(default_factory=list)
    bp: dict[str, Any] | None = None
    fsi: list[dict[str, Any]] = field(default_factory=list)
    tr: list[dict[str, Any]] = field(default_factory=list)
    fa_bank: list[dict[str, Any]] = field(default_factory=list)
    fa_custodial: list[dict[str, Any]] = field(default_factory=list)
    fa_equity: list[dict[str, Any]] = field(default_factory=list)
    fa_insurance: list[dict[str, Any]] = field(default_factory=list)
    fa_interest: list[dict[str, Any]] = field(default_factory=list)
    fa_immovable: list[dict[str, Any]] = field(default_factory=list)
    fa_other: list[dict[str, Any]] = field(default_factory=list)
    fa_signing: list[dict[str, Any]] = field(default_factory=list)
    fa_trust: list[dict[str, Any]] = field(default_factory=list)
    fa_income: list[dict[str, Any]] = field(default_factory=list)
    tds: list[dict[str, Any]] = field(default_factory=list)
    advance_tax: list[dict[str, Any]] = field(default_factory=list)
    deductions: list[dict[str, Any]] = field(default_factory=list)
    ei: list[dict[str, Any]] = field(default_factory=list)
    al: list[dict[str, Any]] = field(default_factory=list)
    losses: list[dict[str, Any]] = field(default_factory=list)
    si: list[dict[str, Any]] = field(default_factory=list)
    esop: list[dict[str, Any]] = field(default_factory=list)
    spi: list[dict[str, Any]] = field(default_factory=list)
    total_income: Decimal | None = None
    tax_payable: Decimal | None = None
    refund_due: Decimal | None = None


def parse_filed_itr_bytes(
    raw: bytes,
    *,
    assessment_year: str | None = None,
    file_format: str | None = None,
) -> ParsedFiledItr:
    """Parse one stored ITR file. ``assessment_year`` is the portal year."""
    if not raw:
        raise FiledItrParseError("The ITR file is empty.")
    fmt = file_format or _detect_format(raw)
    document = _load_document(raw, fmt)
    form_key, form = _form_root(document)
    parsed_ay = _assessment_year(form, form_key, assessment_year)
    parsed = ParsedFiledItr(
        assessment_year=parsed_ay,
        financial_year=_financial_year(parsed_ay),
        itr_type=form_key,
        pan=None,
        file_format=fmt,
        headline={},
    )
    _fill_headline(parsed, form, form_key)
    _fill_salary(parsed, form, form_key)
    _fill_hp(parsed, form, form_key)
    _fill_os(parsed, form, form_key)
    _fill_cg(parsed, form)
    _fill_bp(parsed, form, form_key)
    _fill_fsi_tr(parsed, form)
    _fill_fa(parsed, form)
    _fill_tax_credits(parsed, form, form_key)
    _fill_deductions(parsed, form, form_key)
    _fill_ei_al(parsed, form)
    _fill_losses(parsed, form)
    _fill_si_esop_spi(parsed, form)
    parsed.pan = parsed.headline.get("pan")
    parsed.total_income = parsed.headline.get("total_income")
    net_tax = parsed.headline.get("net_tax_liability")
    parsed.tax_payable = (
        net_tax if net_tax is not None else parsed.headline.get("bal_tax_payable")
    )
    parsed.refund_due = parsed.headline.get("refund_due")
    return parsed


def _detect_format(raw: bytes) -> str:
    text = raw.lstrip()
    if text.startswith(b"{") or text.startswith(b"\xef\xbb\xbf{"):
        return "json"
    if text.startswith(b"<"):
        return "xml"
    raise FiledItrParseError("The ITR file is neither JSON nor XML.")


def _load_document(raw: bytes, file_format: str) -> dict[str, Any]:
    if file_format == "json":
        try:
            document = json.loads(raw.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FiledItrParseError("Could not read the ITR JSON.") from exc
        if not isinstance(document, dict):
            raise FiledItrParseError("The ITR JSON is not an object.")
        return document
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise FiledItrParseError("Could not read the ITR XML.") from exc
    converted = _xml_to_obj(root)
    tag = _local(root.tag)
    if tag.upper() == "ITR":
        return {"ITR": converted} if not isinstance(converted, dict) or "ITR" not in converted else converted
    if isinstance(converted, dict):
        return converted
    raise FiledItrParseError("The ITR XML has no return body.")


def _xml_to_obj(elem: ET.Element) -> Any:
    children = list(elem)
    if not children:
        text = (elem.text or "").strip()
        return text
    grouped: dict[str, Any] = {}
    for child in children:
        tag = _local(child.tag)
        value = _xml_to_obj(child)
        if tag in grouped:
            current = grouped[tag]
            if not isinstance(current, list):
                grouped[tag] = [current]
            grouped[tag].append(value)
        else:
            grouped[tag] = value
    return grouped


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _form_root(document: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    itr = document.get("ITR") if isinstance(document.get("ITR"), dict) else document
    if not isinstance(itr, dict):
        raise FiledItrParseError("The ITR file has no ITR root.")
    for key in _FORM_KEYS:
        form = itr.get(key)
        if isinstance(form, dict):
            return key, form
    sugam = itr.get("ITR4S")
    if isinstance(sugam, dict):
        return "ITR4", sugam
    raise FiledItrParseError("The file is not ITR-1, ITR-2, ITR-3, or ITR-4.")


def _income_block(form: dict[str, Any]) -> dict[str, Any]:
    return _obj(
        form.get("ITR1_IncomeDeductions")
        or form.get("IncomeDeductions")
        or form.get("ITR4_IncomeDeductions")
        or form.get("ITR4S_IncomeDeductions")
    )


def _tax_block(form: dict[str, Any]) -> dict[str, Any]:
    return _obj(
        form.get("ITR1_TaxComputation")
        or form.get("TaxComputation")
        or form.get("ITR4S_TaxComputation")
    )


def _assessment_year(
    form: dict[str, Any], form_key: str, fallback: str | None
) -> str:
    form_block = _obj(form.get(f"Form_{form_key}") or form.get("Form_ITR4S"))
    raw = _text(form_block.get("AssessmentYear")) or (fallback or "")
    match = _AY.match(raw.strip())
    if not match:
        if fallback and _AY.match(fallback.strip()):
            return _normalize_ay(fallback.strip())
        raise FiledItrParseError("Could not read the assessment year.")
    return _normalize_ay(raw.strip())


def _normalize_ay(raw: str) -> str:
    match = _AY.match(raw)
    if not match:
        raise FiledItrParseError("Could not read the assessment year.")
    start = int(match.group(1))
    end = match.group(2) or f"{(start + 1) % 100:02d}"
    return f"{start}-{end}"


def _financial_year(assessment_year: str) -> str:
    start = int(assessment_year.split("-", 1)[0]) - 1
    return f"{str(start)[2:]}-{(start + 1) % 100:02d}"


def _fill_headline(parsed: ParsedFiledItr, form: dict[str, Any], form_key: str) -> None:
    personal = _personal(form, form_key)
    filing = _filing(form, form_key)
    address = _obj(personal.get("Address"))
    name = _obj(personal.get("AssesseeName"))
    part_b = _obj(form.get("PartB-TI") or form.get("PartB_TI"))
    tti = _obj(form.get("PartB_TTI") or form.get("PartB-TTI"))
    income = _income_block(form)
    tax = _tax_block(form)
    tax_paid = _obj(
        _obj(tti.get("TaxPaid")).get("TaxesPaid")
        or _obj(form.get("TaxPaid")).get("TaxesPaid")
        or form.get("TaxPaid")
    )
    refund = _obj(tti.get("Refund") or form.get("Refund"))
    computation = _obj(tti.get("ComputationOfTaxLiability"))
    tax_on_ti = _obj(computation.get("TaxPayableOnTI"))
    interest = _obj(computation.get("IntrstPay") or tax.get("IntrstPay"))
    cap = _obj(part_b.get("CapGain"))
    os_block = _obj(part_b.get("IncFromOS"))
    aadhaar = _text(personal.get("AadhaarCardNo") or personal.get("Aadhaar"))
    banks = _refund_banks(refund)
    parsed.headline = {
        "first_name": _clip(_text(name.get("FirstName")), 125),
        "middle_name": _clip(_text(name.get("MiddleName")), 125),
        "last_name": _clip(
            _text(name.get("SurNameOrOrgName") or name.get("LastName")), 125
        ),
        "pan": _pan(personal.get("PAN") or personal.get("Pan")),
        "dob": _date(personal.get("DOB")),
        "status": _clip(_text(personal.get("Status")), 5),
        "aadhaar_last4": aadhaar[-4:] if aadhaar and len(aadhaar) >= 4 else None,
        "residence_no": _clip(_text(address.get("ResidenceNo")), 50),
        "residence_name": _clip(_text(address.get("ResidenceName")), 125),
        "road_or_street": _clip(_text(address.get("RoadOrStreet")), 125),
        "locality": _clip(_text(address.get("LocalityOrArea")), 125),
        "city": _clip(_text(address.get("CityOrTownOrDistrict")), 50),
        "state_code": _clip(_text(address.get("StateCode")), 5),
        "country_code": _clip(_text(address.get("CountryCode")), 5),
        "pin_code": _clip(_text(address.get("PinCode")), 10),
        "zip_code": _clip(_text(address.get("ZipCode")), 20),
        "mobile": _clip(_text(address.get("MobileNo")), 15),
        "email": _clip(_text(address.get("EmailAddress")), 125),
        "residential_status": _clip(_text(filing.get("ResidentialStatus")), 10),
        "conditions_res_status": _clip(_text(filing.get("ConditionsResStatus")), 10),
        "return_file_sec": _clip(_text(filing.get("ReturnFileSec")), 10),
        "opt_out_new_tax_regime": _clip(
            _text(
                filing.get("OptOutNewTaxRegime")
                or filing.get("NewTaxRegime")
                or filing.get("OptingNewTaxRegime")
            ),
            5,
        ),
        "asset_out_india_flag": _clip(
            _text(tti.get("AssetOutIndiaFlag") or filing.get("AssetOutIndiaFlag")),
            5,
        ),
        "salary_income": _first_money(part_b.get("Salaries"), income.get("IncomeFromSal")),
        "hp_income": _first_money(
            part_b.get("IncomeFromHP"),
            income.get("TotalIncomeChargeableUnHP"),
            income.get("TotalIncomeOfHP"),
        ),
        "bp_income": _first_money(
            part_b.get("ProfBusGain"),
            part_b.get("IncomeFromBusinessProf"),
            income.get("IncomeFromBusinessProf"),
        ),
        "total_stcg": _money(_obj(cap.get("ShortTerm")).get("TotalShortTerm")),
        "total_ltcg": _money(_obj(cap.get("LongTerm")).get("TotalLongTerm")),
        "total_cg": _first_money(cap.get("TotalCapGains"), income.get("TotalCapGain")),
        "os_income": _first_money(os_block.get("TotIncFromOS"), income.get("IncomeOthSrc")),
        "gross_total_income": _first_money(
            part_b.get("GrossTotalIncome"), income.get("GrossTotIncome")
        ),
        "total_income": _first_money(part_b.get("TotalIncome"), income.get("TotalIncome")),
        "via_deductions": _first_money(
            part_b.get("DeductionsUnderScheduleVIA"),
            income.get("DeductUndChapVIA"),
            _obj(income.get("UsrDeductUndChapVIA")).get("TotalChapVIADeductions"),
            _obj(income.get("DeductUndChapVIA")).get("TotalChapVIADeductions"),
        ),
        "special_rate_income": _first_money(
            part_b.get("IncChargeableTaxSplRates"),
            part_b.get("IncChargeTaxSplRate111A112"),
        ),
        "tax_at_normal_rates": _money(tax_on_ti.get("TaxAtNormalRatesOnAggrInc")),
        "tax_at_special_rates": _money(tax_on_ti.get("TaxAtSpecialRates")),
        "rebate_87a": _first_money(computation.get("Rebate87A"), tax.get("Rebate87A")),
        "surcharge": _first_money(
            computation.get("TotalSurcharge"), tax.get("TotalSurcharge")
        ),
        "cess": _first_money(
            computation.get("EducationCess"),
            tax.get("EducationCess"),
            tax.get("HealthEduCess"),
        ),
        "gross_tax": _first_money(
            computation.get("GrossTaxLiability"), tax.get("GrossTaxLiability")
        ),
        "net_tax_liability": _first_money(
            computation.get("NetTaxLiability"), tax.get("NetTaxLiability")
        ),
        "interest_234a": _first_money(interest.get("IntrstPayUs234A"), tax.get("IntrstPayUs234A")),
        "interest_234b": _first_money(interest.get("IntrstPayUs234B"), tax.get("IntrstPayUs234B")),
        "interest_234c": _first_money(interest.get("IntrstPayUs234C"), tax.get("IntrstPayUs234C")),
        "fee_234f": _first_money(interest.get("LateFilingFee234F"), tax.get("LateFilingFee234F")),
        "advance_tax_total": _money(tax_paid.get("AdvanceTax")),
        "tds_total": _money(tax_paid.get("TDS")),
        "tcs_total": _money(tax_paid.get("TCS")),
        "self_assessment_tax": _money(tax_paid.get("SelfAssessmentTax")),
        "total_taxes_paid": _money(tax_paid.get("TotalTaxesPaid")),
        "refund_due": _money(refund.get("RefundDue")),
        "bal_tax_payable": _first_money(
            _obj(tti.get("TaxPaid")).get("BalTaxPayable"),
            _obj(form.get("TaxPaid")).get("BalTaxPayable"),
        ),
        "verification_json": _obj(form.get("Verification")) or {},
        "refund_banks_json": banks,
        "filing_flags_json": {
            key: filing.get(key)
            for key in (
                "SeventhProvisio139",
                "CompDirectorPrvYrFlg",
                "HeldUnlistedEqShrPrYrFlg",
                "BenefitUs115HFlg",
            )
            if filing.get(key) not in (None, "")
        },
    }


def _personal(form: dict[str, Any], form_key: str) -> dict[str, Any]:
    if form_key in {"ITR1", "ITR4"}:
        return _obj(form.get("PersonalInfo"))
    return _obj(_obj(form.get("PartA_GEN1")).get("PersonalInfo") or form.get("PersonalInfo"))


def _filing(form: dict[str, Any], form_key: str) -> dict[str, Any]:
    if form_key in {"ITR1", "ITR4"}:
        return _obj(form.get("FilingStatus"))
    return _obj(_obj(form.get("PartA_GEN1")).get("FilingStatus") or form.get("FilingStatus"))


def _refund_banks(refund: dict[str, Any]) -> list[dict[str, Any]]:
    details = _obj(refund.get("BankAccountDtls"))
    rows = []
    for item in _as_list(details.get("AddtnlBankDetails")):
        row = _obj(item)
        if not row:
            continue
        rows.append(
            {
                "ifsc": _text(row.get("IFSCCode")),
                "bank_name": _text(row.get("BankName")),
                "account_no": _text(row.get("BankAccountNo")),
                "use_for_refund": row.get("UseForRefund"),
            }
        )
    return rows


def _fill_salary(parsed: ParsedFiledItr, form: dict[str, Any], form_key: str) -> None:
    schedule = _obj(form.get("ScheduleS"))
    for item in _as_list(schedule.get("Salaries")):
        row = _obj(item)
        salarys = _obj(row.get("Salarys") or row.get("SalarysDtls") or row)
        address = _obj(row.get("AddressDetail") or row.get("Address"))
        parsed.salary.append(
            {
                "employer_name": _clip(_text(row.get("NameOfEmployer")), 125),
                "nature_of_employment": _clip(_text(row.get("NatureOfEmployment")), 10),
                "tan": _clip(_text(row.get("TANofEmployer")), 10),
                "addr_detail": _clip(_text(address.get("AddrDetail")), 200),
                "city": _clip(_text(address.get("CityOrTownOrDistrict")), 50),
                "state_code": _clip(_text(address.get("StateCode")), 5),
                "pin_code": _clip(_text(address.get("PinCode") or address.get("ZipCode")), 10),
                "gross_salary": _money(salarys.get("GrossSalary")),
                "salary": _money(salarys.get("Salary")),
                "value_of_perquisites": _money(salarys.get("ValueOfPerquisites")),
                "profits_in_lieu": _money(salarys.get("ProfitsinLieuOfSalary")),
                "tds_on_salary": None,
            }
        )
    tds1 = _obj(form.get("ScheduleTDS1") or form.get("TDSonSalaries"))
    tds_rows = _as_list(tds1.get("TDSonSalary") or tds1.get("TDSonSalaries"))
    by_tan = {
        _text(_obj(_obj(item).get("EmployerOrDeductorOrCollectDetl")).get("TAN")): item
        for item in tds_rows
    }
    for row in parsed.salary:
        match = by_tan.get(row.get("tan") or "")
        if match:
            row["tds_on_salary"] = _money(_obj(match).get("TotalTDSSal"))
    if parsed.salary:
        return
    income = _income_block(form)
    if not income or _first_money(income.get("GrossSalary"), income.get("IncomeFromSal")) is None:
        if form_key in {"ITR1", "ITR4"}:
            for item in tds_rows:
                row = _obj(item)
                det = _obj(row.get("EmployerOrDeductorOrCollectDetl"))
                parsed.salary.append(
                    {
                        "employer_name": _clip(
                            _text(det.get("EmployerOrDeductorOrCollecterName")), 125
                        ),
                        "nature_of_employment": None,
                        "tan": _clip(_text(det.get("TAN")), 10),
                        "addr_detail": None,
                        "city": None,
                        "state_code": None,
                        "pin_code": None,
                        "gross_salary": _money(row.get("IncChrgSal")),
                        "salary": _money(row.get("IncChrgSal")),
                        "value_of_perquisites": None,
                        "profits_in_lieu": None,
                        "tds_on_salary": _money(row.get("TotalTDSSal")),
                    }
                )
        return
    parsed.salary.append(
        {
            "employer_name": None,
            "nature_of_employment": None,
            "tan": None,
            "addr_detail": None,
            "city": None,
            "state_code": None,
            "pin_code": None,
            "gross_salary": _money(income.get("GrossSalary")),
            "salary": _first_money(income.get("Salary"), income.get("IncomeFromSal")),
            "value_of_perquisites": _money(income.get("PerquisitesValue")),
            "profits_in_lieu": _money(income.get("ProfitsInSalary")),
            "tds_on_salary": parsed.headline.get("tds_total"),
        }
    )


def _fill_hp(parsed: ParsedFiledItr, form: dict[str, Any], form_key: str) -> None:
    schedule = _obj(form.get("ScheduleHP"))
    rows = _as_list(schedule.get("PropertyDetails"))
    income = _income_block(form)
    if not rows and form_key in {"ITR1", "ITR4"}:
        rows = _as_list(income.get("PropertyDetails"))
    for item in rows:
        row = _obj(item)
        address = _obj(row.get("AddressDetailWithZipCode") or row.get("AddressDetail"))
        rent = _obj(row.get("Rentdetails") or row.get("RentDetails"))
        parsed.hp.append(
            {
                "hp_sno": _int(row.get("HPSNo")),
                "if_let_out": _clip(_text(row.get("ifLetOut")), 5),
                "addr_detail": _clip(_text(address.get("AddrDetail")), 200),
                "city": _clip(_text(address.get("CityOrTownOrDistrict")), 50),
                "state_code": _clip(_text(address.get("StateCode")), 5),
                "pin_code": _clip(_text(address.get("PinCode")), 10),
                "zip_code": _clip(_text(address.get("ZipCode")), 20),
                "assessee_share_pct": _money(row.get("AsseseeShareProperty")),
                "co_owned_flag": _clip(_text(row.get("PropCoOwnedFlg")), 5),
                "annual_letable_value": _first_money(
                    rent.get("AnnualLetableValue"), row.get("AnnualLetableValue")
                ),
                "rent_received": _first_money(
                    rent.get("AnnualOfPropOwned"),
                    rent.get("RentReceived"),
                    rent.get("AnnualLetableValue"),
                ),
                "municipal_taxes": _first_money(rent.get("TotalUnrealizedAndTax"), rent.get("TaxPaidlocalAuth")),
                "standard_deduction": _first_money(rent.get("ThirtyPercentOfBalance"), rent.get("StandardDeduction")),
                "interest_housing_loan": _first_money(rent.get("IntOnBorwCap"), row.get("IntOnBorwCap")),
                "income_of_hp": _first_money(
                    rent.get("IncomeOfHP"), row.get("TotalIncomeChargeableUnHP")
                ),
                "tenants_json": [_obj(item) for item in _as_list(row.get("TenantDetails"))],
                "co_owners_json": [_obj(item) for item in _as_list(row.get("CoOwners"))],
            }
        )
    if parsed.hp or form_key not in {"ITR1", "ITR4"}:
        return
    hp_income = _first_money(
        income.get("TotalIncomeChargeableUnHP"), income.get("TotalIncomeOfHP")
    )
    rent = _money(income.get("GrossRentReceived"))
    if not any(
        value not in (None, Decimal(0))
        for value in (hp_income, rent, _money(income.get("InterestPayable")))
    ):
        return
    parsed.hp.append(
        {
            "hp_sno": 1,
            "if_let_out": _clip(_text(income.get("TypeOfHP")), 5),
            "addr_detail": None,
            "city": None,
            "state_code": None,
            "pin_code": None,
            "zip_code": None,
            "assessee_share_pct": None,
            "co_owned_flag": None,
            "annual_letable_value": _first_money(
                income.get("AnnualValue"), income.get("GrossRentReceived")
            ),
            "rent_received": rent,
            "municipal_taxes": _money(income.get("TaxPaidlocalAuth")),
            "standard_deduction": _money(income.get("AnnualValue30Percent")),
            "interest_housing_loan": _money(income.get("InterestPayable")),
            "income_of_hp": hp_income,
            "tenants_json": [],
            "co_owners_json": [],
        }
    )


def _fill_os(parsed: ParsedFiledItr, form: dict[str, Any], form_key: str) -> None:
    schedule = _obj(form.get("ScheduleOS"))
    block = _obj(schedule.get("IncOthThanOwnRaceHorse") or schedule)
    interest_map = (
        ("savings", "IntrstFrmSavingBank"),
        ("term_deposit", "IntrstFrmTermDeposit"),
        ("refund", "IntrstFrmIncmTaxRefund"),
        ("other", "IntrstFrmOthers"),
    )
    for kind, key in interest_map:
        amount = _money(block.get(key))
        if amount is None:
            continue
        parsed.os_interest.append(
            {"interest_kind": kind, "gross_amount": amount, "country_code": None, "description": None}
        )
    dividend = _money(block.get("DividendGross"))
    if dividend is not None:
        parsed.os_dividends.append(
            {"dividend_kind": "gross", "gross_amount": dividend, "country_code": None}
        )
    for kind, key in (
        ("family_pension", "FamilyPension"),
        ("lottery", "LtryPzzlChrgblUs115BB"),
        ("other", "AnyOtherIncome"),
    ):
        amount = _money(block.get(key))
        if amount is None:
            continue
        parsed.os_other.append(
            {"nature_code": kind, "nature_desc": kind, "amount": amount}
        )
    dtaa = _obj(block.get("IncChargblSplRateOS") or schedule.get("IncChargblSplRateOS"))
    for item in _as_list(dtaa.get("NRIIncTaxDtls") or dtaa.get("DTAAOSDtls")):
        row = _obj(item)
        parsed.os_dtaa.append(
            {
                "country_code": _clip(_text(row.get("CountryCodeExcludingIndia") or row.get("CountryCode")), 5),
                "country_name": _clip(_text(row.get("CountryName")), 55),
                "nature_of_income": _clip(_text(row.get("NatureOfIncome") or row.get("ItemNoIncl")), 125),
                "section_code": _clip(_text(row.get("SectionCode") or row.get("DTAARate")), 20),
                "income_amount": _first_money(row.get("IncomeAmount"), row.get("AmtOfInc")),
                "tax_amount": _first_money(row.get("TaxAmount"), row.get("TaxPaid")),
            }
        )
    if parsed.os_interest or parsed.os_dividends or parsed.os_other:
        return
    income = _income_block(form)
    others = _obj(income.get("OthersInc"))
    for item in _as_list(others.get("OthersIncDtlsOthSrc")):
        row = _obj(item)
        parsed.os_other.append(
            {
                "nature_code": _clip(_text(row.get("OthSrcNatureDesc") or row.get("NatureDesc")), 32),
                "nature_desc": _clip(_text(row.get("OthSrcOthNatOfInc") or row.get("OthNatOfInc")), 125),
                "amount": _first_money(row.get("OthSrcOthAmount"), row.get("OthAmount")),
            }
        )


def _fill_cg(parsed: ParsedFiledItr, form: dict[str, Any]) -> None:
    part_b = _obj(form.get("PartB-TI") or form.get("PartB_TI"))
    cap = _obj(part_b.get("CapGain"))
    short = _obj(cap.get("ShortTerm"))
    long = _obj(cap.get("LongTerm"))
    buckets = (
        ("STCG_15", short.get("ShortTerm15Per")),
        ("STCG_20", short.get("ShortTerm20Per")),
        ("STCG_30", short.get("ShortTerm30Per")),
        ("STCG_APP", short.get("ShortTermAppRate")),
        ("STCG_DTAA", short.get("ShortTermSplRateDTAA")),
        ("LTCG_10", long.get("LongTerm10Per")),
        ("LTCG_12_5", long.get("LongTerm12_5Per")),
        ("LTCG_20", long.get("LongTerm20Per")),
        ("LTCG_DTAA", long.get("LongTermSplRateDTAA")),
    )
    for code, amount in buckets:
        money = _money(amount)
        if money is None:
            continue
        parsed.cg.append({"bucket_code": code, "income_amount": money, "tax_amount": None})
    if parsed.cg:
        return
    schedule = _obj(form.get("ScheduleCGFor23") or form.get("ScheduleCG"))
    stcg = _money(_obj(schedule.get("ShortTermCapGainFor23")).get("TotalSTCG"))
    ltcg = _money(_obj(schedule.get("LongTermCapGain23")).get("TotalLTCG"))
    if stcg is not None:
        parsed.cg.append({"bucket_code": "STCG", "income_amount": stcg, "tax_amount": None})
    if ltcg is not None:
        parsed.cg.append({"bucket_code": "LTCG", "income_amount": ltcg, "tax_amount": None})


def _fill_bp(parsed: ParsedFiledItr, form: dict[str, Any], form_key: str) -> None:
    schedule = _obj(form.get("ScheduleBP") or form.get("ScheduleBPForITR4S"))
    income = _income_block(form)
    ad = _obj(schedule.get("PersumptiveInc44AD") or income.get("PersumptiveInc44AD"))
    ada = _obj(schedule.get("PersumptiveInc44ADA") or income.get("PersumptiveInc44ADA"))
    ae = _obj(schedule.get("PersumptiveInc44AE") or income.get("PersumptiveInc44AE"))
    normal = _first_money(
        schedule.get("IncChrgUnHdProftGain"),
        ae.get("IncChargeableUnderBus"),
        _obj(form.get("PartB-TI")).get("ProfBusGain"),
    )
    ad_inc = _first_money(
        ad.get("TotPersumptiveInc44AD"),
        ad.get("Income44AD"),
        income.get("IncomeFromBusinessProf"),
    )
    ada_inc = _first_money(ada.get("TotPersumptiveInc44ADA"), ada.get("Income44ADA"))
    ae_inc = _first_money(
        ae.get("TotPersumptiveInc44AE"),
        ae.get("TotPersumInc44AE"),
        ae.get("Income44AE"),
    )
    if not any(value is not None for value in (normal, ad_inc, ada_inc, ae_inc)) and form_key not in {
        "ITR3",
        "ITR4",
    }:
        return
    if form_key not in {"ITR3", "ITR4"} and not schedule:
        return
    parsed.bp = {
        "has_44ad": bool(ad) or ad_inc is not None,
        "income_44ad": ad_inc,
        "has_44ada": bool(ada) or ada_inc is not None,
        "income_44ada": ada_inc,
        "has_44ae": bool(ae) or ae_inc is not None,
        "income_44ae": ae_inc,
        "normal_business_income": normal,
        "presumptive_total": _sum_money(ad_inc, ada_inc, ae_inc),
    }


def _fill_fsi_tr(parsed: ParsedFiledItr, form: dict[str, Any]) -> None:
    fsi = _obj(form.get("ScheduleFSI"))
    for item in _as_list(fsi.get("ScheduleFSIDtls") or fsi.get("CountryWise")):
        row = _obj(item)
        parsed.fsi.append(
            {
                "country_name": _clip(_text(row.get("CountryName")), 55),
                "country_code": _clip(_text(row.get("CountryCodeExcludingIndia")), 5),
                "tax_id_no": _clip(_text(row.get("TaxIdentificationNo")), 20),
                **_fsi_head(row, "IncFromSal", "sal"),
                **_fsi_head(row, "IncFromHP", "hp"),
                **_fsi_head(row, "IncFromBP", "bp"),
                **_fsi_head(row, "IncCapGain", "cg"),
                **_fsi_head(row, "IncOthSrc", "os"),
                "total_income": _money(_obj(row.get("TotalCountryWise")).get("IncFrmOutsideInd")),
                "total_tax_paid_out": _money(_obj(row.get("TotalCountryWise")).get("TaxPaidOutsideInd")),
                "total_tax_payable_ind": _money(_obj(row.get("TotalCountryWise")).get("TaxPayableinInd")),
                "total_relief": _money(_obj(row.get("TotalCountryWise")).get("TaxReliefinInd")),
            }
        )
    tr = _obj(form.get("ScheduleTR1") or form.get("ScheduleTR"))
    for item in _as_list(tr.get("ScheduleTR") or tr.get("ScheduleTR1")):
        row = _obj(item)
        parsed.tr.append(
            {
                "country_name": _clip(_text(row.get("CountryName")), 55),
                "country_code": _clip(
                    _text(row.get("CountryCodeExcludingIndia") or row.get("CountryCode")), 5
                ),
                "tax_id_no": _clip(_text(row.get("TaxIdentificationNo")), 20),
                "tax_paid_outside_india": _first_money(
                    row.get("TaxPaidOutsideIndia"), row.get("TaxPaidOutsideInd")
                ),
                "tax_relief_outside_india": _first_money(
                    row.get("TaxReliefOutsideIndia"), row.get("TaxReliefOutsideInd")
                ),
                "relief_claimed_us_section": _clip(
                    _text(row.get("ReliefClaimedUsSection") or row.get("Section")), 10
                ),
            }
        )


def _fsi_head(row: dict[str, Any], key: str, prefix: str) -> dict[str, Any]:
    block = _obj(row.get(key))
    data = {
        f"{prefix}_income": _first_money(block.get("IncFrmOutsideInd"), block.get("Income")),
        f"{prefix}_tax_paid_out": _money(block.get("TaxPaidOutsideInd")),
        f"{prefix}_tax_payable_ind": _money(block.get("TaxPayableinInd")),
        f"{prefix}_relief": _money(block.get("TaxReliefinInd")),
    }
    if prefix == "sal":
        data["sal_dtaa_flag"] = _clip(_text(block.get("DTAAReliefUs90or90A")), 5)
    return data


def _fill_fa(parsed: ParsedFiledItr, form: dict[str, Any]) -> None:
    fa = _obj(form.get("ScheduleFA"))
    for item in _as_list(fa.get("DetailsForiegnBank")):
        row = _obj(item)
        parsed.fa_bank.append(_fa_place(row) | {
            "bank_name": _clip(_text(row.get("Bankname") or row.get("NameOfInstitution")), 125),
            "address": _clip(_text(row.get("AddressOfBank") or row.get("AddressOfInstitution")), 200),
            "account_number": _clip(_text(row.get("ForeignAccountNumber")), 34),
            "owner_status": _clip(_text(row.get("OwnerStatus")), 30),
            "open_date": _date(row.get("AccOpenDate")),
            "peak_balance": _money(row.get("PeakBalanceDuringYear")),
            "closing_balance": _money(row.get("ClosingBalance")),
            "interest_accrued": _money(row.get("IntrstAccured")),
        })
    for item in _as_list(fa.get("DtlsForeignCustodialAcc")):
        row = _obj(item)
        parsed.fa_custodial.append(_fa_place(row) | {
            "institution_name": _clip(_text(row.get("FinancialInstName") or row.get("NameOfInstitution")), 125),
            "address": _clip(_text(row.get("AddressOfInstitution") or row.get("AddressOfEntity")), 200),
            "account_number": _clip(_text(row.get("AccountNumber")), 34),
            "status": _clip(_text(row.get("Status")), 30),
            "open_date": _date(row.get("AccOpenDate")),
            "peak_balance": _money(row.get("PeakBalanceDuringPeriod")),
            "closing_balance": _money(row.get("ClosingBalance")),
            "gross_amt_paid": _money(row.get("GrossAmtPaidCredited")),
            "nature_of_amount": _clip(_text(row.get("NatureOfAmount")), 50),
        })
    for item in _as_list(fa.get("DtlsForeignEquityDebtInterest")):
        row = _obj(item)
        parsed.fa_equity.append(_fa_place(row) | {
            "entity_name": _clip(_text(row.get("NameOfEntity")), 125),
            "address": _clip(_text(row.get("AddressOfEntity")), 200),
            "nature_of_entity": _clip(_text(row.get("NatureOfEntity")), 50),
            "date_acquired": _date(row.get("InterestAcquiringDate") or row.get("DateAcquired")),
            "initial_value": _money(row.get("InitialValOfInvstmnt")),
            "peak_value": _money(row.get("PeakBalanceDuringPeriod")),
            "closing_value": _money(row.get("ClosingBalance")),
            "gross_amt_paid": _money(row.get("TotGrossAmtPaidCredited")),
            "gross_proceeds": _money(row.get("TotGrossProceeds")),
        })
    for item in _as_list(fa.get("DtlsForeignCashValueInsurance")):
        row = _obj(item)
        parsed.fa_insurance.append(_fa_place(row) | {
            "institution_name": _clip(_text(row.get("NameOfInstitution") or row.get("FinancialInstName")), 125),
            "address": _clip(_text(row.get("AddressOfInstitution")), 200),
            "contract_date": _date(row.get("DateOfContract")),
            "cash_value": _money(row.get("CashValOrSurrenderVal")),
            "gross_amt_paid": _money(row.get("TotGrossAmtPaidCredited")),
        })
    for item in _as_list(fa.get("DetailsFinancialInterest")):
        row = _obj(item)
        parsed.fa_interest.append(_fa_place(row) | {
            "nature_of_entity": _clip(_text(row.get("NatureOfEntity")), 50),
            "entity_name": _clip(_text(row.get("NameOfEntity")), 125),
            "address": _clip(_text(row.get("AddressOfEntity")), 200),
            "nature_of_interest": _clip(_text(row.get("NatureOfInterest")), 50),
            "date_held": _date(row.get("DateHeld")),
            "total_investment": _money(row.get("TotalInvestment")),
            "income_from_interest": _money(row.get("IncFromInt")),
            "nature_of_inc": _clip(_text(row.get("NatureOfInc")), 50),
            "tax_amt": _money(row.get("TaxAmt")),
            "tax_sch": _clip(_text(row.get("TaxSch")), 20),
        })
    for item in _as_list(fa.get("DetailsImmovableProperty")):
        row = _obj(item)
        parsed.fa_immovable.append(_fa_place(row) | {
            "address": _clip(_text(row.get("AddressOfProperty") or row.get("AddressOfEntity")), 200),
            "ownership": _clip(_text(row.get("Ownership")), 30),
            "date_acq": _date(row.get("DateOfAcq")),
            "total_investment": _money(row.get("TotalInvestment")),
            "income_from_property": _money(row.get("IncDrvProperty")),
            "nature_of_inc": _clip(_text(row.get("NatureOfInc")), 50),
            "tax_amt": _money(row.get("TaxAmt")),
            "tax_sch": _clip(_text(row.get("TaxSch") or row.get("IncTaxSch")), 20),
        })
    for item in _as_list(fa.get("DetailsOthAssets")):
        row = _obj(item)
        parsed.fa_other.append(_fa_place(row) | {
            "nature_of_asset": _clip(_text(row.get("NatureOfAsset")), 50),
            "ownership": _clip(_text(row.get("Ownership")), 30),
            "date_acq": _date(row.get("DateOfAcq")),
            "total_investment": _money(row.get("TotalInvestment")),
            "income": _first_money(row.get("IncDrvAsset"), row.get("Income")),
            "nature_of_inc": _clip(_text(row.get("NatureOfInc")), 50),
            "tax_amt": _money(row.get("TaxAmt")),
            "tax_sch": _clip(_text(row.get("TaxSch") or row.get("IncTaxSch")), 20),
        })
    for item in _as_list(fa.get("DetailsOfAccntsHvngSigningAuth")):
        row = _obj(item)
        parsed.fa_signing.append(_fa_place(row) | {
            "institution_name": _clip(_text(row.get("NameOfInstitution")), 125),
            "address": _clip(_text(row.get("AddressOfInstitution")), 200),
            "name_in_account": _clip(_text(row.get("NameInAccount")), 125),
            "account_number": _clip(_text(row.get("AccountNumber") or row.get("ForeignAccountNumber")), 34),
            "peak_balance": _money(row.get("PeakBalanceOrInvestment")),
            "income_flag": _clip(_text(row.get("IncAccruedTaxFlag") or row.get("WhetherIncTaxable")), 5),
            "income_accrued": _money(row.get("IncAccruedInAcc")),
            "income_offered_amt": _money(row.get("IncOfferedAmt")),
            "income_offered_sch": _clip(_text(row.get("IncOfferedSch")), 20),
        })
    for item in _as_list(fa.get("DetailsOfTrustOutIndiaTrustee")):
        row = _obj(item)
        parsed.fa_trust.append(_fa_place(row) | {
            "trust_name": _clip(_text(row.get("NameOfTrust")), 125),
            "trust_address": _clip(_text(row.get("AddressOfTrust")), 200),
            "other_trustees": _clip(_text(row.get("NameOfOtherTrustees")), 200),
            "settlor": _clip(_text(row.get("NameOfSettlor")), 200),
            "beneficiaries": _clip(_text(row.get("NameOfBeneficiaries")), 200),
            "date_held": _date(row.get("DateHeld")),
            "income_flag": _clip(_text(row.get("WhetherIncTaxable")), 5),
            "income_from_trust": _money(row.get("IncDrvFromTrust")),
            "income_offered_amt": _money(row.get("IncOfferedAmt")),
            "income_offered_sch": _clip(_text(row.get("IncOfferedSch")), 20),
        })
    for item in _as_list(fa.get("DetailsOfOthSourcesIncOutsideIndia")):
        row = _obj(item)
        parsed.fa_income.append(_fa_place(row) | {
            "person_name": _clip(_text(row.get("NameOfPerson")), 125),
            "person_address": _clip(_text(row.get("AddressOfPerson")), 200),
            "income_derived": _money(row.get("IncDrvOutsideInd")),
            "nature_of_inc": _clip(_text(row.get("NatureOfInc")), 50),
            "tax_flag": _clip(_text(row.get("WhetherTaxPaid") or row.get("TaxPaidOutsideIndFlg")), 5),
            "income_offered_amt": _money(row.get("IncOfferedAmt")),
            "income_offered_sch": _clip(_text(row.get("IncOfferedSch")), 20),
        })


def _fa_place(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "country_name": _clip(_text(row.get("CountryName")), 55),
        "country_code": _clip(
            _text(row.get("CountryCodeExcludingIndia") or row.get("CountryCode")), 5
        ),
        "zip_code": _clip(_text(row.get("ZipCode")), 20),
    }


def _fill_tax_credits(parsed: ParsedFiledItr, form: dict[str, Any], form_key: str) -> None:
    tds1 = _obj(form.get("ScheduleTDS1") or form.get("TDSonSalaries"))
    for item in _as_list(tds1.get("TDSonSalary") or tds1.get("TDSonSalaries")):
        row = _obj(item)
        det = _obj(row.get("EmployerOrDeductorOrCollectDetl"))
        credit = {
            "deduction_kind": "salary",
            "tan": _clip(_text(det.get("TAN") or row.get("TANOfDeductor")), 10),
            "deductor_name": _clip(_text(det.get("EmployerOrDeductorOrCollecterName")), 125),
            "section_code": "192",
            "income_charged": _money(row.get("IncChrgSal")),
            "tax_deducted": _first_money(row.get("TotalTDSSal"), row.get("TDSClaimed"), row.get("TDSDeducted")),
        }
        if _keep_credit(credit):
            parsed.tds.append(credit)
    tds2 = _obj(form.get("ScheduleTDS2") or form.get("TDSonOthThanSals"))
    for item in _as_list(
        tds2.get("TDSOthThanSalaryDtls")
        or tds2.get("TDSonOthThanSal")
        or tds2.get("TDSonOthThanSalDtls")
    ):
        row = _obj(item)
        det = _obj(row.get("EmployerOrDeductorOrCollectDetl"))
        credit = {
            "deduction_kind": "non_salary",
            "tan": _clip(_text(det.get("TAN") or row.get("TANOfDeductor") or row.get("TAN")), 10),
            "deductor_name": _clip(
                _text(det.get("EmployerOrDeductorOrCollecterName") or row.get("DeductorName")),
                125,
            ),
            "section_code": _clip(
                _text(row.get("TDSSection") or row.get("Section") or row.get("HeadOfIncome")),
                20,
            ),
            "income_charged": _first_money(row.get("AmtForTaxDeduct"), row.get("GrossAmount")),
            "tax_deducted": _first_money(
                row.get("TotalTDSOnAmtPaid"),
                row.get("ClaimOutOfTotTDSOnAmtPaid"),
                row.get("TDSClaimed"),
                row.get("TDSDeducted"),
            ),
        }
        if _keep_credit(credit):
            parsed.tds.append(credit)
    tds3 = _obj(form.get("ScheduleTDS3") or form.get("ScheduleTDS3Dtls"))
    for item in _as_list(tds3.get("TDS3Details") or tds3.get("ScheduleTDS3Dtls")):
        row = _obj(item)
        credit = {
            "deduction_kind": "property",
            "tan": _clip(_text(row.get("PANofTenant") or row.get("TAN")), 10),
            "deductor_name": _clip(_text(row.get("NameOfTenant")), 125),
            "section_code": "194IA",
            "income_charged": _first_money(row.get("GrossAmount"), row.get("HeadOfIncome")),
            "tax_deducted": _first_money(row.get("TDSDeducted"), row.get("TaxDeducted")),
        }
        if _keep_credit(credit):
            parsed.tds.append(credit)
    tcs = _obj(form.get("ScheduleTCS"))
    for item in _as_list(tcs.get("TCS") or tcs.get("ScheduleTCSDtls")):
        row = _obj(item)
        det = _obj(row.get("EmployerOrDeductorOrCollectDetl"))
        credit = {
            "deduction_kind": "tcs",
            "tan": _clip(_text(det.get("TAN") or row.get("TAN")), 10),
            "deductor_name": _clip(_text(det.get("EmployerOrDeductorOrCollecterName")), 125),
            "section_code": _clip(_text(row.get("TCSSection")), 20),
            "income_charged": _first_money(row.get("AmtTaxCollected"), row.get("TotalTCS")),
            "tax_deducted": _first_money(row.get("TotalTCS"), row.get("AmtTCSClaimed")),
        }
        if _keep_credit(credit):
            parsed.tds.append(credit)
    schedule_it = _obj(form.get("ScheduleIT") or form.get("TaxPayments"))
    for item in _as_list(schedule_it.get("TaxPayment") or schedule_it.get("TaxPayments")):
        row = _obj(item)
        challan = {
            "bsr_code": _clip(_text(row.get("BSRCode")), 7),
            "deposit_date": _date(row.get("DateDep")),
            "challan_serial": _clip(_text(row.get("SrlNoOfChaln")), 10),
            "amount": _money(row.get("Amt")),
            "payment_kind": "challan",
        }
        if challan["bsr_code"] or challan["challan_serial"] or challan["amount"] not in (None, Decimal(0)):
            parsed.advance_tax.append(challan)


def _fill_deductions(parsed: ParsedFiledItr, form: dict[str, Any], form_key: str) -> None:
    via = _obj(form.get("ScheduleVIA"))
    claimed = _obj(via.get("UsrDeductUndChapVIA"))
    eligible = _obj(via.get("DeductUndChapVIA"))
    if not claimed and not eligible:
        income = _income_block(form)
        claimed = _obj(income.get("UsrDeductUndChapVIA"))
        eligible = _obj(income.get("DeductUndChapVIA"))
        if not claimed and not eligible:
            eligible = _obj(income)
            claimed = eligible
    keys = sorted({key for key in list(claimed) + list(eligible) if str(key).startswith("Section") or str(key).startswith("AnyOth")})
    for key in keys:
        claimed_amt = _money(claimed.get(key) if not isinstance(claimed.get(key), dict) else None)
        eligible_amt = _money(eligible.get(key) if not isinstance(eligible.get(key), dict) else None)
        if claimed_amt is None and eligible_amt is None:
            continue
        if (claimed_amt or Decimal(0)) == 0 and (eligible_amt or Decimal(0)) == 0:
            continue
        parsed.deductions.append(
            {
                "section_code": _clip(str(key).replace("Section", ""), 20),
                "amount_claimed": claimed_amt,
                "amount_eligible": eligible_amt,
                "details": {},
            }
        )


def _fill_ei_al(parsed: ParsedFiledItr, form: dict[str, Any]) -> None:
    ei = _obj(form.get("ScheduleEI"))
    for kind, key in (
        ("interest", "InterestInc"),
        ("dividend", "DividendInc"),
        ("agriculture", "NetAgriIncOrOthrIncRule7"),
        ("other", "Others"),
        ("not_chargeable", "IncNotChrgblToTax"),
    ):
        amount = _money(ei.get(key))
        if amount is None:
            continue
        parsed.ei.append({"exempt_kind": kind, "description": kind, "amount": amount})
    others = _obj(ei.get("OthersInc"))
    for item in _as_list(others.get("OthersIncDtls")):
        row = _obj(item)
        parsed.ei.append(
            {
                "exempt_kind": _clip(_text(row.get("NatureDesc")), 32),
                "description": _clip(_text(row.get("OthNatOfInc")), 125),
                "amount": _money(row.get("OthAmount")),
            }
        )
    al = _obj(form.get("ScheduleAL"))
    for item in _as_list(al.get("ImmovableDetails")):
        row = _obj(item)
        parsed.al.append(
            {
                "asset_kind": "immovable",
                "description": _clip(_text(row.get("Description")), 125),
                "amount": _money(row.get("Amount")),
                "movable_bucket": None,
                "address_json": _obj(row.get("AddressAL")) or None,
            }
        )
    movable = _obj(al.get("MovableAsset"))
    for key, amount in movable.items():
        money = _money(amount)
        if money is None:
            continue
        parsed.al.append(
            {
                "asset_kind": "movable",
                "description": _clip(str(key), 125),
                "amount": money,
                "movable_bucket": _clip(str(key), 32),
                "address_json": None,
            }
        )
    liability = _money(al.get("LiabilityInRelatAssets"))
    if liability is not None:
        parsed.al.append(
            {
                "asset_kind": "liability",
                "description": "Liability related to assets",
                "amount": liability,
                "movable_bucket": None,
                "address_json": None,
            }
        )


_CFL_HEADS = (
    ("HP", "TotalHPPTILossCF"),
    ("STCG", "TotalSTCGPTILossCF"),
    ("LTCG", "TotalLTCGPTILossCF"),
    ("OS_RACE", "OthSrcLossRaceHorseCF"),
    ("TOTAL", "TotalLossCF"),
)
_CFL_SUMMARY = {
    "TotalOfBFLossesEarlierYrs": "brought_fwd",
    "AdjTotBFLossInBFLA": "remaining",
    "CurrentAYloss": "remaining",
    "TotalLossCFSummary": "cf_next",
}


def _loss_row(
    *,
    schedule_code: str,
    head: str,
    year_label: str | None = None,
    brought_fwd: Decimal | None = None,
    set_off: Decimal | None = None,
    remaining: Decimal | None = None,
    cf_next: Decimal | None = None,
) -> dict[str, Any] | None:
    if all(value is None for value in (brought_fwd, set_off, remaining, cf_next)):
        return None
    if all(
        value is None or value == 0
        for value in (brought_fwd, set_off, remaining, cf_next)
    ):
        return None
    return {
        "schedule_code": schedule_code,
        "loss_year_label": _clip(year_label, 20) if year_label else None,
        "head_or_bucket": _clip(head, 32),
        "amount_brought_fwd": brought_fwd,
        "amount_set_off": set_off,
        "amount_remaining": remaining,
        "amount_cf_next": cf_next,
    }


def _cfl_detail(block: dict[str, Any]) -> dict[str, Any]:
    return (
        _obj(block.get("CarryFwdLossDetail"))
        or _obj(block.get("LossSummaryDetail"))
        or block
    )


def _append_cfl_heads(
    parsed: ParsedFiledItr,
    *,
    year_label: str | None,
    detail: dict[str, Any],
    field: str,
) -> None:
    for head, key in _CFL_HEADS:
        amount = _money(detail.get(key))
        kwargs = {
            "brought_fwd": amount if field == "brought_fwd" else None,
            "set_off": amount if field == "set_off" else None,
            "remaining": amount if field == "remaining" else None,
            "cf_next": amount if field == "cf_next" else None,
        }
        row = _loss_row(
            schedule_code="CFL",
            head=head,
            year_label=year_label,
            **kwargs,
        )
        if row is not None:
            parsed.losses.append(row)


def _fill_losses(parsed: ParsedFiledItr, form: dict[str, Any]) -> None:
    cfl = _obj(form.get("ScheduleCFL"))
    for key, value in cfl.items():
        block = _obj(value)
        if not block:
            continue
        label = str(key)
        if label.startswith("LossCFFrom"):
            _append_cfl_heads(
                parsed,
                year_label=label,
                detail=_cfl_detail(block),
                field="brought_fwd",
            )
            continue
        summary_field = _CFL_SUMMARY.get(label)
        if summary_field is None:
            continue
        _append_cfl_heads(
            parsed,
            year_label=label,
            detail=_cfl_detail(block),
            field=summary_field,
        )
    cyla = _obj(form.get("ScheduleCYLA"))
    for key, value in cyla.items():
        block = _obj(_obj(value).get("IncCYLA"))
        if not block:
            continue
        row = _loss_row(
            schedule_code="CYLA",
            head=str(key),
            set_off=_sum_money(
                _money(block.get("HPlossCurYrSetoff")),
                _money(block.get("OthSrcLossNoRaceHorseSetoff")),
            ),
            remaining=_money(block.get("IncOfCurYrAfterSetOff")),
        )
        if row is not None:
            parsed.losses.append(row)
    bfla = _obj(form.get("ScheduleBFLA"))
    for key, value in bfla.items():
        block = _obj(_obj(value).get("IncBFLA"))
        if not block:
            continue
        row = _loss_row(
            schedule_code="BFLA",
            head=str(key),
            set_off=_money(block.get("BFlossPrevYrUndSameHeadSetoff")),
            remaining=_money(block.get("IncOfCurYrAfterSetOffBFLosses")),
        )
        if row is not None:
            parsed.losses.append(row)


def _fill_si_esop_spi(parsed: ParsedFiledItr, form: dict[str, Any]) -> None:
    si = _obj(form.get("ScheduleSI"))
    for item in _as_list(si.get("SplCodeRateTax")):
        row = _obj(item)
        parsed.si.append(
            {
                "sec_code": _clip(_text(row.get("SecCode")), 20),
                "special_rate_percent": _money(row.get("SplRatePercent")),
                "special_rate_income": _money(row.get("SplRateInc")),
                "special_rate_tax": _money(row.get("SplRateIncTax")),
            }
        )
    esop = _obj(form.get("ScheduleESOP") or form.get("ScheduleUs24") )
    for item in _as_list(esop.get("ScheduleESOPDtls") or esop.get("ESOPDtls") or ([esop] if esop.get("PANOfStartup") or esop.get("PanOfStartUp") else [])):
        row = _obj(item)
        parsed.esop.append(
            {
                "pan_of_startup": _pan(row.get("PANOfStartup") or row.get("PanOfStartUp") or row.get("PAN")),
                "dpiit_reg_no": _clip(_text(row.get("DPIITRegNo") or row.get("DpiitRegNo")), 30),
                "tax_year_label": _clip(_text(row.get("TaxYear") or row.get("AssessmentYear")), 10),
                "tax_attributed_amt": _first_money(row.get("TaxAttributedAmt"), row.get("AmtTaxDefrdUs80IAC")),
                "year_blocks": row,
            }
        )
    spi = _obj(form.get("ScheduleSPI"))
    for item in _as_list(spi.get("SpecifiedPerson") or spi.get("ScheduleSPIDtls")):
        row = _obj(item)
        parsed.spi.append(
            {
                "specified_person_name": _clip(_text(row.get("SpecifiedPersonName") or row.get("Name")), 125),
                "pan": _pan(row.get("PAN") or row.get("PANOfSpouse")),
                "aadhaar": _clip(_text(row.get("Aadhaar") or row.get("AadhaarOfSpouse")), 12),
                "relationship": _clip(_text(row.get("Relationship")), 30),
                "amount_included": _first_money(row.get("AmtIncluded"), row.get("Amount")),
                "head_income_included": _clip(_text(row.get("HeadIncIncluded") or row.get("HeadOfIncome")), 32),
            }
        )


def _keep_credit(row: dict[str, Any]) -> bool:
    income = row.get("income_charged")
    tax = row.get("tax_deducted")
    return bool(row.get("tan")) or income not in (None, Decimal(0)) or tax not in (None, Decimal(0))


def _obj(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    if value is None or value == "":
        return []
    if isinstance(value, list):
        return value
    return [value]


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _clip(value: str | None, size: int) -> str | None:
    if value is None:
        return None
    return value[:size]


def _pan(value: Any) -> str | None:
    text = (_text(value) or "").upper()
    return text if _PAN.match(text) else None


def _money(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    if isinstance(value, dict):
        return None
    try:
        return Decimal(str(value).replace(",", ""))
    except (InvalidOperation, ValueError):
        return None


def _first_money(*values: Any) -> Decimal | None:
    for value in values:
        money = _money(value)
        if money is not None:
            return money
    return None


def _int(value: Any) -> int | None:
    money = _money(value)
    if money is None:
        return None
    try:
        return int(money)
    except (TypeError, ValueError):
        return None


def _date(value: Any) -> date | None:
    text = _text(value)
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _sum_money(*values: Decimal | None) -> Decimal | None:
    present = [value for value in values if value is not None]
    if not present:
        return None
    return sum(present, Decimal(0))
