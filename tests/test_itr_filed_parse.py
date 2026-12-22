"""Filed ITR JSON and XML map onto canonical fact rows."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.portal.itr_filed_parse import FiledItrParseError, parse_filed_itr_bytes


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
