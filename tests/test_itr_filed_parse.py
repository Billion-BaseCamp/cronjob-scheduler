"""Filed ITR JSON and XML map onto canonical fact rows."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import inspect

from app.portal.itr_filed_parse import (
    FiledItrParseError,
    ParsedFiledItr,
    parse_filed_itr_bytes,
)
from nucleus.models.itr_filed import (
    ITRFiledAdvanceTax,
    ITRFiledALAsset,
    ITRFiledBPSummary,
    ITRFiledCGBucket,
    ITRFiledDeduction,
    ITRFiledEIExempt,
    ITRFiledESOP,
    ITRFiledFABankAccount,
    ITRFiledFACashValueInsurance,
    ITRFiledFACustodialAccount,
    ITRFiledFAEquityDebt,
    ITRFiledFAFinancialInterest,
    ITRFiledFAForeignTrust,
    ITRFiledFAImmovableProperty,
    ITRFiledFAOtherAsset,
    ITRFiledFAOtherForeignIncome,
    ITRFiledFASigningAuthority,
    ITRFiledFSICountry,
    ITRFiledHeadline,
    ITRFiledHPProperty,
    ITRFiledLossSetoff,
    ITRFiledOSDividend,
    ITRFiledOSDtaa,
    ITRFiledOSInterest,
    ITRFiledOSOtherLine,
    ITRFiledSalaryEmployer,
    ITRFiledSISpecialRate,
    ITRFiledSPI,
    ITRFiledTaxDeducted,
    ITRFiledTRCountry,
)

_MIXIN = {"id", "filed_year_summary_id", "created_at", "updated_at"}
_FACT_FIELDS = (
    ("headline", ITRFiledHeadline, True),
    ("salary", ITRFiledSalaryEmployer, False),
    ("hp", ITRFiledHPProperty, False),
    ("os_interest", ITRFiledOSInterest, False),
    ("os_dividends", ITRFiledOSDividend, False),
    ("os_other", ITRFiledOSOtherLine, False),
    ("os_dtaa", ITRFiledOSDtaa, False),
    ("cg", ITRFiledCGBucket, False),
    ("bp", ITRFiledBPSummary, True),
    ("fsi", ITRFiledFSICountry, False),
    ("tr", ITRFiledTRCountry, False),
    ("fa_bank", ITRFiledFABankAccount, False),
    ("fa_custodial", ITRFiledFACustodialAccount, False),
    ("fa_equity", ITRFiledFAEquityDebt, False),
    ("fa_insurance", ITRFiledFACashValueInsurance, False),
    ("fa_interest", ITRFiledFAFinancialInterest, False),
    ("fa_immovable", ITRFiledFAImmovableProperty, False),
    ("fa_other", ITRFiledFAOtherAsset, False),
    ("fa_signing", ITRFiledFASigningAuthority, False),
    ("fa_trust", ITRFiledFAForeignTrust, False),
    ("fa_income", ITRFiledFAOtherForeignIncome, False),
    ("tds", ITRFiledTaxDeducted, False),
    ("advance_tax", ITRFiledAdvanceTax, False),
    ("deductions", ITRFiledDeduction, False),
    ("ei", ITRFiledEIExempt, False),
    ("al", ITRFiledALAsset, False),
    ("losses", ITRFiledLossSetoff, False),
    ("si", ITRFiledSISpecialRate, False),
    ("esop", ITRFiledESOP, False),
    ("spi", ITRFiledSPI, False),
)


def _itr2_json() -> bytes:
    return b"""
    {
      "ITR": {
        "ITR2": {
          "Form_ITR2": {"FormName": "ITR-2", "AssessmentYear": "2026"},
          "PartA_GEN1": {
            "PersonalInfo": {
              "AssesseeName": {"FirstName": "TEST", "SurNameOrOrgName": "ASSESSEE"},
              "PAN": "AAAAA1234A",
              "DOB": "1991-01-21",
              "Status": "I",
              "Address": {"CityOrTownOrDistrict": "PUNE", "StateCode": "19", "PinCode": "411001"}
            },
            "FilingStatus": {"ResidentialStatus": "RES", "ReturnFileSec": "11"}
          },
          "ScheduleS": {
            "Salaries": [{
              "NameOfEmployer": "ACME LTD",
              "NatureOfEmployment": "OTH",
              "TANofEmployer": "PNEA12345B",
              "AddressDetail": {"AddrDetail": "FC ROAD", "CityOrTownOrDistrict": "PUNE", "StateCode": "19", "PinCode": "411004"},
              "Salarys": {"GrossSalary": 100000, "Salary": 100000, "ValueOfPerquisites": 0, "ProfitsinLieuOfSalary": 0}
            }],
            "TotIncUnderHeadSalaries": 100000
          },
          "ScheduleFSI": {
            "ScheduleFSIDtls": [{
              "CountryName": "UNITED STATES",
              "CountryCodeExcludingIndia": "2",
              "TaxIdentificationNo": "123",
              "IncFromSal": {"IncFrmOutsideInd": 10, "TaxPaidOutsideInd": 1, "TaxPayableinInd": 1, "TaxReliefinInd": 1},
              "TotalCountryWise": {"IncFrmOutsideInd": 10, "TaxPaidOutsideInd": 1, "TaxPayableinInd": 1, "TaxReliefinInd": 1}
            }]
          },
          "ScheduleFA": {
            "DetailsForiegnBank": [{
              "CountryName": "UNITED STATES",
              "CountryCodeExcludingIndia": "2",
              "Bankname": "TEST BANK",
              "AddressOfBank": "1 MAIN ST",
              "ZipCode": "10001",
              "ForeignAccountNumber": "123456",
              "OwnerStatus": "OWNER",
              "AccOpenDate": "2020-01-01",
              "PeakBalanceDuringYear": 50,
              "ClosingBalance": 40,
              "IntrstAccured": 2
            }]
          },
          "PartB-TI": {
            "Salaries": 100000,
            "GrossTotalIncome": 100000,
            "TotalIncome": 100000,
            "CapGain": {"ShortTerm": {"TotalShortTerm": 0}, "LongTerm": {"TotalLongTerm": 0}, "TotalCapGains": 0}
          },
          "PartB_TTI": {
            "ComputationOfTaxLiability": {"NetTaxLiability": 0, "GrossTaxLiability": 0},
            "TaxPaid": {"TaxesPaid": {"AdvanceTax": 0, "TDS": 0, "TCS": 0, "SelfAssessmentTax": 0, "TotalTaxesPaid": 0}, "BalTaxPayable": 0},
            "Refund": {"RefundDue": 0}
          }
        }
      }
    }
    """


def _itr2_xml() -> bytes:
    return b"""<?xml version="1.0"?>
    <ITR>
      <ITR2>
        <Form_ITR2><AssessmentYear>2020</AssessmentYear></Form_ITR2>
        <PartA_GEN1>
          <PersonalInfo>
            <AssesseeName><FirstName>TEST</FirstName><SurNameOrOrgName>ASSESSEE</SurNameOrOrgName></AssesseeName>
            <PAN>AAAAA1234A</PAN>
            <DOB>1991-01-21</DOB>
            <Status>I</Status>
          </PersonalInfo>
          <FilingStatus><ResidentialStatus>NOR</ResidentialStatus><ReturnFileSec>11</ReturnFileSec></FilingStatus>
        </PartA_GEN1>
        <ScheduleS>
          <Salaries>
            <NameOfEmployer>ACME LTD</NameOfEmployer>
            <TANofEmployer>PNEA12345B</TANofEmployer>
            <Salarys><GrossSalary>100000</GrossSalary><Salary>100000</Salary></Salarys>
          </Salaries>
        </ScheduleS>
        <PartB-TI><Salaries>100000</Salaries><GrossTotalIncome>100000</GrossTotalIncome><TotalIncome>100000</TotalIncome></PartB-TI>
        <PartB_TTI>
          <ComputationOfTaxLiability><NetTaxLiability>5000</NetTaxLiability></ComputationOfTaxLiability>
          <Refund><RefundDue>0</RefundDue></Refund>
        </PartB_TTI>
      </ITR2>
    </ITR>
    """


def test_json_itr2_reads_salary_fsi_and_fa() -> None:
    parsed = parse_filed_itr_bytes(_itr2_json(), assessment_year="2026-27")
    assert parsed.assessment_year == "2026-27"
    assert parsed.financial_year == "25-26"
    assert parsed.itr_type == "ITR2"
    assert parsed.file_format == "json"
    assert parsed.pan == "AAAAA1234A"
    assert parsed.salary[0]["employer_name"] == "ACME LTD"
    assert parsed.salary[0]["gross_salary"] == Decimal("100000")
    assert parsed.fsi[0]["country_name"] == "UNITED STATES"
    assert parsed.fa_bank[0]["bank_name"] == "TEST BANK"
    assert parsed.total_income == Decimal("100000")


def test_xml_itr2_reads_salary_and_ay() -> None:
    parsed = parse_filed_itr_bytes(_itr2_xml(), assessment_year="2020-21", file_format="xml")
    assert parsed.assessment_year == "2020-21"
    assert parsed.financial_year == "19-20"
    assert parsed.file_format == "xml"
    assert parsed.salary[0]["tan"] == "PNEA12345B"
    assert parsed.headline["net_tax_liability"] == Decimal("5000")


def test_empty_file_fails() -> None:
    with pytest.raises(FiledItrParseError):
        parse_filed_itr_bytes(b"")


def _itr1_json() -> bytes:
    return b"""
    {
      "ITR": {
        "ITR1": {
          "Form_ITR1": {"FormName": "ITR-1", "AssessmentYear": "2026"},
          "PersonalInfo": {
            "AssesseeName": {"FirstName": "TEST", "SurNameOrOrgName": "ASSESSEE"},
            "PAN": "AAAAA1234A",
            "DOB": "1991-01-21",
            "Status": "I"
          },
          "FilingStatus": {"ResidentialStatus": "RES", "ReturnFileSec": "11"},
          "ITR1_IncomeDeductions": {
            "GrossSalary": 0,
            "IncomeFromSal": 80000,
            "GrossTotIncome": 80000,
            "TotalIncome": 80000
          },
          "ITR1_TaxComputation": {"NetTaxLiability": 0, "GrossTaxLiability": 0},
          "TaxPaid": {"TaxesPaid": {"TotalTaxesPaid": 0}, "BalTaxPayable": 2500},
          "Refund": {"RefundDue": 0}
        }
      }
    }
    """


def _itr4_json() -> bytes:
    return b"""
    {
      "ITR": {
        "ITR4": {
          "Form_ITR4": {"FormName": "ITR-4", "AssessmentYear": "2026"},
          "PersonalInfo": {
            "AssesseeName": {"FirstName": "TEST", "SurNameOrOrgName": "FIRM"},
            "PAN": "AAAAA1234A",
            "Status": "F"
          },
          "FilingStatus": {"ResidentialStatus": "RES", "ReturnFileSec": "11"},
          "IncomeDeductions": {
            "IncomeFromBusinessProf": 120000,
            "GrossTotIncome": 120000,
            "TotalIncome": 120000
          },
          "TaxComputation": {"NetTaxLiability": 0, "GrossTaxLiability": 0},
          "Refund": {"RefundDue": 0}
        }
      }
    }
    """


def _itr3_json() -> bytes:
    return b"""
    {
      "ITR": {
        "ITR3": {
          "Form_ITR3": {"FormName": "ITR-3", "AssessmentYear": "2026"},
          "PartA_GEN1": {
            "PersonalInfo": {
              "AssesseeName": {"FirstName": "TEST", "SurNameOrOrgName": "ASSESSEE"},
              "PAN": "AAAAA1234A",
              "Status": "I"
            },
            "FilingStatus": {"ResidentialStatus": "RES", "ReturnFileSec": "11"}
          },
          "PartB-TI": {
            "Salaries": 0,
            "ProfBusGain": 90000,
            "GrossTotalIncome": 90000,
            "TotalIncome": 90000,
            "CapGain": {
              "ShortTerm": {"ShortTerm20Per": 0, "ShortTerm30Per": 4000, "TotalShortTerm": 4000},
              "LongTerm": {"TotalLongTerm": 0},
              "TotalCapGains": 4000
            }
          },
          "PartB_TTI": {
            "ComputationOfTaxLiability": {"NetTaxLiability": 0, "GrossTaxLiability": 0},
            "TaxPaid": {"BalTaxPayable": 1800},
            "Refund": {"RefundDue": 0}
          },
          "ScheduleBP": {"IncChrgUnHdProftGain": 90000},
          "ScheduleCFL": {
            "LossCFFromPrevYrToAY": {
              "CarryFwdLossDetail": {
                "DateOfFiling": "2025-07-31",
                "TotalHPPTILossCF": 15000,
                "TotalSTCGPTILossCF": 0,
                "TotalLTCGPTILossCF": 0
              }
            },
            "TotalOfBFLossesEarlierYrs": {
              "LossSummaryDetail": {
                "TotalHPPTILossCF": 15000,
                "TotalSTCGPTILossCF": 0,
                "TotalLTCGPTILossCF": 0
              }
            },
            "TotalLossCFSummary": {
              "LossSummaryDetail": {
                "TotalHPPTILossCF": 12000,
                "TotalSTCGPTILossCF": 0,
                "TotalLTCGPTILossCF": 0
              }
            }
          },
          "ScheduleCYLA": {
            "Salary": {
              "IncCYLA": {
                "IncOfCurYrUnderThatHead": 0,
                "HPlossCurYrSetoff": 3000,
                "OthSrcLossNoRaceHorseSetoff": 0,
                "IncOfCurYrAfterSetOff": 0
              }
            }
          },
          "ScheduleBFLA": {
            "HP": {
              "IncBFLA": {
                "IncOfCurYrUndHeadFromCYLA": 0,
                "BFlossPrevYrUndSameHeadSetoff": 3000,
                "IncOfCurYrAfterSetOffBFLosses": 0
              }
            }
          }
        }
      }
    }
    """


def _model_columns(model) -> set[str]:
    return {column.key for column in inspect(model).columns} - _MIXIN


def _assert_keys(parsed: ParsedFiledItr) -> None:
    for field, model, single in _FACT_FIELDS:
        value = getattr(parsed, field)
        rows = [value] if single and value else ([] if single else value)
        allowed = _model_columns(model)
        for row in rows:
            extra = set(row) - allowed
            assert not extra, f"{field} has keys that are not {model.__name__} columns: {extra}"


def test_zero_net_tax_is_kept_and_not_replaced_by_balance() -> None:
    parsed = parse_filed_itr_bytes(_itr1_json(), assessment_year="2026-27")
    assert parsed.itr_type == "ITR1"
    assert parsed.headline["salary_income"] == Decimal("80000")
    assert parsed.headline["net_tax_liability"] == Decimal("0")
    assert parsed.tax_payable == Decimal("0")
    _assert_keys(parsed)


def test_itr3_keeps_stcg_30_and_cfl_heads() -> None:
    parsed = parse_filed_itr_bytes(_itr3_json(), assessment_year="2026-27")
    assert parsed.itr_type == "ITR3"
    assert parsed.headline["salary_income"] == Decimal("0")
    buckets = {row["bucket_code"]: row["income_amount"] for row in parsed.cg}
    assert buckets["STCG_20"] == Decimal("0")
    assert buckets["STCG_30"] == Decimal("4000")
    cfl = [row for row in parsed.losses if row["schedule_code"] == "CFL"]
    brought = next(
        row
        for row in cfl
        if row["loss_year_label"] == "LossCFFromPrevYrToAY" and row["head_or_bucket"] == "HP"
    )
    carried = next(
        row
        for row in cfl
        if row["loss_year_label"] == "TotalLossCFSummary" and row["head_or_bucket"] == "HP"
    )
    assert brought["amount_brought_fwd"] == Decimal("15000")
    assert brought["amount_cf_next"] is None
    assert carried["amount_cf_next"] == Decimal("12000")
    assert carried["amount_brought_fwd"] is None
    cyla = next(row for row in parsed.losses if row["schedule_code"] == "CYLA")
    assert cyla["amount_set_off"] == Decimal("3000")
    bfla = next(row for row in parsed.losses if row["schedule_code"] == "BFLA")
    assert bfla["amount_set_off"] == Decimal("3000")
    _assert_keys(parsed)


def test_itr4_json_maps_business_income() -> None:
    parsed = parse_filed_itr_bytes(_itr4_json(), assessment_year="2026-27")
    assert parsed.itr_type == "ITR4"
    assert parsed.total_income == Decimal("120000")
    assert parsed.bp is not None
    assert parsed.bp["income_44ad"] == Decimal("120000") or parsed.bp["normal_business_income"] == Decimal("120000")
    _assert_keys(parsed)


def _itr4s_xml() -> bytes:
    return b"""<?xml version="1.0"?>
    <ITR>
      <ITR4S>
        <Form_ITR4S>
          <FormName>ITR-4</FormName>
          <AssessmentYear>2019</AssessmentYear>
        </Form_ITR4S>
        <PersonalInfo>
          <AssesseeName>
            <FirstName>TEST</FirstName>
            <SurNameOrOrgName>HUF</SurNameOrOrgName>
          </AssesseeName>
          <PAN>AAAAA1234A</PAN>
          <DOB>1980-01-01</DOB>
          <Status>H</Status>
        </PersonalInfo>
        <FilingStatus><ReturnFileSec>11</ReturnFileSec></FilingStatus>
        <ITR4S_IncomeDeductions>
          <IncomeFromBusinessProf>120000</IncomeFromBusinessProf>
          <GrossSalary>0</GrossSalary>
          <IncomeFromSal>0</IncomeFromSal>
          <TotalIncomeOfHP>0</TotalIncomeOfHP>
          <IncomeOthSrc>5000</IncomeOthSrc>
          <OthersInc>
            <OthersIncDtlsOthSrc>
              <OthSrcNatureDesc>IFD</OthSrcNatureDesc>
              <OthSrcOthAmount>5000</OthSrcOthAmount>
            </OthersIncDtlsOthSrc>
          </OthersInc>
          <GrossTotIncome>125000</GrossTotIncome>
          <UsrDeductUndChapVIA>
            <Section80C>15000</Section80C>
            <Section80TTA>5000</Section80TTA>
            <TotalChapVIADeductions>20000</TotalChapVIADeductions>
          </UsrDeductUndChapVIA>
          <DeductUndChapVIA>
            <Section80C>15000</Section80C>
            <Section80TTA>0</Section80TTA>
            <TotalChapVIADeductions>15000</TotalChapVIADeductions>
          </DeductUndChapVIA>
          <TotalIncome>105000</TotalIncome>
        </ITR4S_IncomeDeductions>
        <ITR4S_TaxComputation>
          <Rebate87A>0</Rebate87A>
          <EducationCess>200</EducationCess>
          <GrossTaxLiability>5200</GrossTaxLiability>
          <NetTaxLiability>5200</NetTaxLiability>
          <IntrstPay>
            <IntrstPayUs234A>0</IntrstPayUs234A>
            <IntrstPayUs234B>0</IntrstPayUs234B>
            <IntrstPayUs234C>0</IntrstPayUs234C>
            <LateFilingFee234F>0</LateFilingFee234F>
          </IntrstPay>
        </ITR4S_TaxComputation>
        <TaxPaid>
          <TaxesPaid>
            <AdvanceTax>0</AdvanceTax>
            <TDS>8000</TDS>
            <TCS>0</TCS>
            <SelfAssessmentTax>0</SelfAssessmentTax>
            <TotalTaxesPaid>8000</TotalTaxesPaid>
          </TaxesPaid>
          <BalTaxPayable>0</BalTaxPayable>
        </TaxPaid>
        <Refund><RefundDue>2800</RefundDue></Refund>
        <ScheduleBPForITR4S>
          <PersumptiveInc44AD>
            <TotPersumptiveInc44AD>120000</TotPersumptiveInc44AD>
          </PersumptiveInc44AD>
          <PersumptiveInc44AE>
            <TotPersumInc44AE>0</TotPersumInc44AE>
            <IncChargeableUnderBus>120000</IncChargeableUnderBus>
          </PersumptiveInc44AE>
        </ScheduleBPForITR4S>
        <ScheduleIT><TaxPayment><BSRCode></BSRCode></TaxPayment></ScheduleIT>
        <ScheduleTCS>
          <TCS>
            <EmployerOrDeductorOrCollectDetl><TAN></TAN></EmployerOrDeductorOrCollectDetl>
          </TCS>
        </ScheduleTCS>
        <TDSonSalaries>
          <TDSonSalary>
            <EmployerOrDeductorOrCollectDetl><TAN></TAN></EmployerOrDeductorOrCollectDetl>
          </TDSonSalary>
        </TDSonSalaries>
        <TDSonOthThanSals>
          <TDSonOthThanSalDtls>
            <TANOfDeductor>PNEA12345B</TANOfDeductor>
            <TDSDeducted>8000</TDSDeducted>
            <TDSClaimed>8000</TDSClaimed>
            <GrossAmount>120000</GrossAmount>
            <HeadOfIncome>BP</HeadOfIncome>
          </TDSonOthThanSalDtls>
        </TDSonOthThanSals>
        <ScheduleTDS3Dtls>
          <TDS3Details>
            <PANofTenant></PANofTenant>
            <TDSCreditCarriedFwd>0</TDSCreditCarriedFwd>
          </TDS3Details>
        </ScheduleTDS3Dtls>
      </ITR4S>
    </ITR>
    """


def test_itr4s_xml_maps_sugam_blocks() -> None:
    parsed = parse_filed_itr_bytes(_itr4s_xml(), assessment_year="2019-20", file_format="xml")
    assert parsed.itr_type == "ITR4"
    assert parsed.assessment_year == "2019-20"
    assert parsed.file_format == "xml"
    assert parsed.pan == "AAAAA1234A"
    assert parsed.headline["status"] == "H"
    assert parsed.total_income == Decimal("105000")
    assert parsed.headline["bp_income"] == Decimal("120000")
    assert parsed.headline["os_income"] == Decimal("5000")
    assert parsed.headline["via_deductions"] == Decimal("20000")
    assert parsed.headline["tds_total"] == Decimal("8000")
    assert parsed.headline["net_tax_liability"] == Decimal("5200")
    assert parsed.refund_due == Decimal("2800")
    assert parsed.bp is not None
    assert parsed.bp["income_44ad"] == Decimal("120000")
    assert parsed.os_other[0]["amount"] == Decimal("5000")
    assert len(parsed.tds) == 1
    assert parsed.tds[0]["tan"] == "PNEA12345B"
    assert parsed.tds[0]["tax_deducted"] == Decimal("8000")
    assert parsed.tds[0]["income_charged"] == Decimal("120000")
    assert parsed.advance_tax == []
    claimed = {row["section_code"]: row["amount_claimed"] for row in parsed.deductions}
    assert claimed["80C"] == Decimal("15000")
    assert claimed["80TTA"] == Decimal("5000")
    _assert_keys(parsed)


def test_itr5_file_is_rejected() -> None:
    raw = b'{"ITR": {"ITR5": {"Form_ITR5": {"AssessmentYear": "2026"}}}}'
    with pytest.raises(FiledItrParseError, match="ITR-1, ITR-2, ITR-3, or ITR-4"):
        parse_filed_itr_bytes(raw, assessment_year="2026-27")


def test_existing_fixtures_use_only_model_columns() -> None:
    _assert_keys(parse_filed_itr_bytes(_itr2_json(), assessment_year="2026-27"))
    _assert_keys(
        parse_filed_itr_bytes(_itr2_xml(), assessment_year="2020-21", file_format="xml")
    )
    _assert_keys(
        parse_filed_itr_bytes(_itr4s_xml(), assessment_year="2019-20", file_format="xml")
    )
