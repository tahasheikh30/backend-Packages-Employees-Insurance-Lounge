"""The privilege rules, with no database: implication, merging, who may hand out what, and the presets."""
from __future__ import annotations

from uuid import uuid4

import pytest

from app.domain.errors import ValidationFailed
from app.domain.privileges import (
    DIMENSION,
    GRANTABLE,
    IMPLIES,
    Dimension,
    Grant,
    Permission,
    Preset,
    check_shape,
    covers_all,
    expand,
    preset_grants,
)

P = Permission
A, B, C = uuid4(), uuid4(), uuid4()


def g(p, *ids, everything=False):
    return Grant(p, everything=everything, targets=frozenset(ids))


def test_every_permission_has_exactly_one_dimension_and_implications_stay_in_it():
    assert set(DIMENSION) == set(Permission)
    for key, implied in IMPLIES.items():
        for p in implied:
            assert DIMENSION[p] is DIMENSION[key], (key, p)
            assert p not in IMPLIES.get(p, ())


def test_a_write_permission_implies_its_read_with_the_same_scope():
    held = expand([g(P.DEDUCTION_APPROVE, A)])
    assert held[P.DEDUCTION_READ] == g(P.DEDUCTION_READ, A) and P.DEDUCTION_RECONCILE not in held


def test_grants_of_one_permission_add_up_and_everything_wins():
    assert expand([g(P.DEDUCTION_READ, A), g(P.DEDUCTION_READ, B)])[P.DEDUCTION_READ].targets == {A, B}
    merged = expand([g(P.DEDUCTION_READ, A), g(P.DEDUCTION_READ, everything=True)])[P.DEDUCTION_READ]
    assert merged.everything and not merged.targets
    both = expand([g(P.DEDUCTION_APPROVE, A), g(P.DEDUCTION_READ, B)])[P.DEDUCTION_READ]
    assert both.targets == {A, B}                      # implied from A, explicit for B


def test_the_scope_is_per_permission_not_per_user():
    held = expand([g(P.DEDUCTION_APPROVE, A), g(P.PAYROLL_EXPORT, B)])
    assert held[P.DEDUCTION_APPROVE].includes(A) and not held[P.DEDUCTION_APPROVE].includes(B)
    assert held[P.PAYROLL_EXPORT].includes(B) and not held[P.PAYROLL_EXPORT].includes(A)


def test_covers():
    assert g(P.EMPLOYMENT_READ, everything=True).covers(g(P.EMPLOYMENT_READ, A))
    assert g(P.EMPLOYMENT_READ, A, B).covers(g(P.EMPLOYMENT_READ, A))
    assert not g(P.EMPLOYMENT_READ, A).covers(g(P.EMPLOYMENT_READ, A, B))
    assert not g(P.EMPLOYMENT_READ, A).covers(g(P.EMPLOYMENT_READ, everything=True))
    assert not g(P.EMPLOYMENT_READ, everything=True).covers(g(P.EMPLOYMENT_MANAGE, A))


def test_nobody_can_hand_out_more_than_they_hold():
    mine = expand([g(P.DEDUCTION_APPROVE, A, B), g(P.PAYROLL_EXPORT, A)])
    assert covers_all(mine, [g(P.DEDUCTION_APPROVE, A)])
    assert covers_all(mine, [g(P.DEDUCTION_READ, B)])                         # implied read is theirs too
    assert not covers_all(mine, [g(P.DEDUCTION_APPROVE, C)])                  # a company they do not hold
    assert not covers_all(mine, [g(P.DEDUCTION_APPROVE, everything=True)])    # wider than theirs
    assert not covers_all(mine, [g(P.PAYROLL_EXPORT, B)])                     # held for A only
    assert not covers_all(mine, [g(P.DEDUCTION_RECONCILE, A)])                # a permission they lack
    assert not covers_all(mine, [g(P.EMPLOYMENT_MANAGE, A)])                  # its implied read they lack either


def test_granting_a_write_requires_holding_what_it_implies():
    mine = expand([g(P.DEDUCTION_READ, A)])
    assert not covers_all(mine, [g(P.DEDUCTION_APPROVE, A)])


@pytest.mark.parametrize("grants", [
    [g(P.PROFILE_READ_OWN, everything=True)],                          # own-data permissions are not grantable
    [g(P.CLAIM_READ_OWN, everything=True)],
    [g(P.DEDUCTION_READ)],                                             # company permission with no company
    [g(P.DEDUCTION_READ, A, everything=True)],                         # both all and a list
    [g(P.CLAIM_PROCESS)],
    [g(P.AUDIT_READ, A, everything=True)],
    [g(P.USER_MANAGE, A)],                                             # global permission with a list
    [g(P.USER_MANAGE)],                                                # global permission not held
    [g(P.USER_MANAGE, everything=True), g(P.USER_MANAGE, everything=True)],     # twice
])
def test_nonsense_grants_are_rejected(grants):
    with pytest.raises(ValidationFailed):
        check_shape(grants)


def test_sensible_grants_pass():
    check_shape([g(P.DEDUCTION_APPROVE, A), g(P.PAYROLL_EXPORT, everything=True), g(P.USER_READ, everything=True),
                 g(P.CLAIM_READ, B)])


def test_company_hr_preset_matches_what_the_role_used_to_allow():
    held = expand(preset_grants(Preset.COMPANY_HR, {A}))
    assert {p for p in held} == {
        P.EMPLOYMENT_READ, P.EMPLOYMENT_MANAGE, P.ENROLLMENT_READ, P.DEDUCTION_READ, P.DEDUCTION_APPROVE, P.DEDUCTION_RECONCILE,
        P.PAYROLL_EXPORT, P.PAYROLL_FORMAT_READ, P.PAYROLL_FORMAT_MANAGE, P.CATALOGUE_READ}
    assert all(h.targets == {A} for p, h in held.items() if DIMENSION[p] is Dimension.COMPANY)


def test_group_admin_preset_is_every_company_but_no_underwriting_and_no_company_creation():
    held = expand(preset_grants(Preset.GROUP_ADMIN))
    assert held[P.DEDUCTION_APPROVE].everything and held[P.USER_MANAGE].everything and held[P.PRIVILEGE_MANAGE].everything
    assert P.CLAIM_PROCESS not in held and P.COMPANY_MANAGE not in held and P.EMPLOYEE_ACCOUNT_MANAGE not in held


def test_underwriter_preset_is_provider_scoped_and_has_no_company_data():
    held = expand(preset_grants(Preset.UNDERWRITER, provider_ids={B}))
    assert held[P.APPLICATION_REVIEW].targets == {B} and held[P.CLAIM_PROCESS].targets == {B}
    assert P.EMPLOYMENT_READ not in held and P.DEDUCTION_READ not in held and P.USER_MANAGE not in held


def test_super_admin_preset_is_everything_grantable_and_nothing_personal():
    held = expand(preset_grants(Preset.SUPER_ADMIN))
    assert set(held) == set(GRANTABLE) and all(h.everything for h in held.values())
    assert P.CLAIM_CREATE_OWN not in held


def test_every_preset_passes_its_own_shape_check_and_can_be_handed_out_by_a_super_admin():
    root = expand(preset_grants(Preset.SUPER_ADMIN))
    for preset, kw in ((Preset.COMPANY_HR, {"company_ids": {A, B}}), (Preset.GROUP_ADMIN, {}), (Preset.UNDERWRITER, {"provider_ids": {C}}),
                       (Preset.SUPER_ADMIN, {})):
        grants = preset_grants(preset, **kw)
        check_shape(grants)
        assert covers_all(root, grants)


def test_a_group_admin_can_make_company_hr_but_not_an_underwriter_or_a_super_admin():
    group = expand(preset_grants(Preset.GROUP_ADMIN))
    assert covers_all(group, preset_grants(Preset.COMPANY_HR, {A}))
    assert not covers_all(group, preset_grants(Preset.UNDERWRITER, provider_ids={B}))
    assert not covers_all(group, preset_grants(Preset.SUPER_ADMIN))


@pytest.mark.parametrize("preset,kw", [(Preset.COMPANY_HR, {}), (Preset.COMPANY_HR, {"provider_ids": {A}}),
                                       (Preset.UNDERWRITER, {}), (Preset.UNDERWRITER, {"company_ids": {A}}),
                                       (Preset.GROUP_ADMIN, {"company_ids": {A}}), (Preset.SUPER_ADMIN, {"provider_ids": {A}})])
def test_presets_reject_the_wrong_kind_of_target(preset, kw):
    with pytest.raises(ValidationFailed):
        preset_grants(preset, **kw)
