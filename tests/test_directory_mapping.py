"""The mapping from a SuccessFactors employment record to the Lounge's view of an employee."""
from __future__ import annotations

from datetime import date

import pytest

from app.domain.directory import DirectoryEmployee, SkippedRecord, map_employment, parse_sf_date
from tests.sf_samples import entity, ms

TODAY = date(2026, 12, 9)


def test_a_full_record_maps_every_field():
    e = map_employment(entity(), TODAY)
    assert e == DirectoryEmployee(sf_user_id="SF1001", is_active=True, company_code="alpha", full_name="Amna Raza", national_id="42101-1234567-1",
                                  work_email="amna@alpha.example", mobile="0300-1234567", department="Finance", grade="G5",
                                  joining_date=date(2020, 1, 15), date_of_birth=date(1990, 5, 20), gender="female")


@pytest.mark.parametrize("value,expected", [(ms(2020, 1, 15), date(2020, 1, 15)), ("2020-01-15T00:00:00Z", date(2020, 1, 15)), ("2020-01-15", date(2020, 1, 15)),
                                            (None, None), ("", None), ("garbage", None), (5, None), ("/Date(abc)/", None)])
def test_sf_dates_in_either_format(value, expected):
    assert parse_sf_date(value) == expected


def test_no_end_date_or_the_open_ended_marker_means_active():
    assert map_employment(entity(), TODAY).is_active is True
    raw = entity()
    raw["endDate"] = None
    assert map_employment(raw, TODAY).is_active is True


def test_an_end_date_in_the_past_means_left_and_one_in_the_future_means_still_here():
    assert map_employment(entity(end=(2026, 11, 30)), TODAY).is_active is False
    assert map_employment(entity(end=(2026, 12, 9)), TODAY).is_active is False
    assert map_employment(entity(end=(2027, 3, 31)), TODAY).is_active is True


def test_a_leaver_is_mapped_even_with_nothing_else_on_file():
    e = map_employment({"userId": "SF7", "endDate": ms(2026, 1, 1)}, TODAY)
    assert isinstance(e, DirectoryEmployee) and e.sf_user_id == "SF7" and e.is_active is False and e.full_name is None and e.national_id is None


@pytest.mark.parametrize("raw", [{}, {"userId": ""}, {"userId": "  "}, {"userId": None}, {"endDate": ms(2030, 1, 1)}])
def test_a_record_without_a_user_id_is_skipped(raw):
    assert map_employment(raw, TODAY) == SkippedRecord(None, "missing_user_id")


def test_the_primary_email_and_phone_are_chosen():
    raw = entity()
    raw["personNav"]["emailNav"] = {"results": [{"emailAddress": "Home@x.example", "isPrimary": False}, {"emailAddress": "Work@Alpha.Example", "isPrimary": True}]}
    raw["personNav"]["phoneNav"] = {"results": [{"phoneNumber": "111", "isPrimary": False}, {"phoneNumber": "0321-7654321", "isPrimary": True}]}
    e = map_employment(raw, TODAY)
    assert e.work_email == "work@alpha.example" and e.mobile == "0321-7654321"


def test_the_national_id_is_the_pakistani_cnic_not_a_passport():
    raw = entity()
    raw["personNav"]["nationalIdNav"] = {"results": [{"country": "GBR", "cardType": "PASSPORT", "nationalId": "X123"},
                                                      {"country": "PAK", "cardType": "CNIC", "nationalId": "4210112345671"}]}
    assert map_employment(raw, TODAY).national_id == "4210112345671"
    raw["personNav"]["nationalIdNav"] = {"results": [{"country": "GBR", "cardType": "PASSPORT", "nationalId": "X123"}]}
    assert map_employment(raw, TODAY).national_id is None


def test_the_job_and_name_in_force_are_the_latest_ones():
    raw = entity()
    raw["jobInfoNav"] = {"results": [{"startDate": ms(2020, 1, 1), "company": "alpha", "department": "Old", "payGrade": "G1"},
                                     {"startDate": ms(2025, 6, 1), "company": "beta", "department": "New", "payGrade": "G7"}]}
    raw["personNav"]["personalInfoNav"] = {"results": [{"startDate": ms(2000, 1, 1), "firstName": "Old", "lastName": "Name"},
                                                        {"startDate": ms(2024, 1, 1), "firstName": "New", "lastName": "Name", "gender": "M"}]}
    e = map_employment(raw, TODAY)
    assert (e.company_code, e.department, e.grade, e.full_name, e.gender) == ("beta", "New", "G7", "New Name", "male")


@pytest.mark.parametrize("nav", [None, [], {}, {"results": []}, "text", 5])
def test_missing_or_odd_navigation_properties_do_not_crash(nav):
    raw = entity()
    raw["personNav"]["emailNav"] = nav
    raw["jobInfoNav"] = nav
    e = map_employment(raw, TODAY)
    assert isinstance(e, DirectoryEmployee) and e.work_email is None and e.company_code is None


def test_a_single_object_instead_of_a_collection_is_accepted():
    raw = entity()
    raw["jobInfoNav"] = {"startDate": ms(2020, 1, 1), "company": "alpha", "department": "Ops"}
    assert map_employment(raw, TODAY).department == "Ops"


def test_blank_values_become_none_and_a_missing_person_is_tolerated():
    raw = entity(department="   ", grade="")
    e = map_employment(raw, TODAY)
    assert e.department is None and e.grade is None
    assert map_employment({"userId": "SF9"}, TODAY).full_name is None
