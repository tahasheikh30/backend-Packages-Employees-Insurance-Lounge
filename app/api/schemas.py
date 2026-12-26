"""Request bodies. Unknown fields are refused, control characters are refused, sizes are bounded,
and booleans are strict (only true/false, never "yes" or 1)."""
from __future__ import annotations

from datetime import date
from datetime import time as Time
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    StringConstraints,
    field_validator,
    model_validator,
)


def _no_control(v: str) -> str:
    if any(ord(c) < 32 or ord(c) == 127 for c in v):
        raise ValueError("contains invalid characters")
    return v


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=254), AfterValidator(_no_control)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120), AfterValidator(_no_control)]
Secret = Annotated[str, StringConstraints(min_length=1, max_length=128), AfterValidator(_no_control)]
Code = Annotated[str, StringConstraints(pattern=r"^[0-9]{6}$")]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LoginIn(Body):
    identifier: Text
    password: Secret


class OtpVerifyIn(Body):
    challenge_id: UUID
    code: Code


class ChallengeIn(Body):
    challenge_id: UUID


class ForgotIn(Body):
    identifier: Text


class ResetIn(Body):
    challenge_id: UUID
    code: Code
    new_password: Secret


class ChangePasswordIn(Body):
    current_password: Secret
    new_password: Secret


class PreferencesIn(Body):
    """Any of the account's choices. At least one must be given."""
    theme: Literal["system", "light", "dark"] | None = None
    density: Literal["comfortable", "compact"] | None = None
    text_size: Literal["normal", "large"] | None = None
    animations: StrictBool | None = None
    email_request_updates: StrictBool | None = None
    email_claim_updates: StrictBool | None = None
    email_renewal_reminders: StrictBool | None = None

    def given(self) -> dict[str, Any]:
        return self.model_dump(exclude_none=True)

    @model_validator(mode="after")
    def _something(self) -> PreferencesIn:
        if not self.given():
            raise ValueError("Say what to change")
        return self


class EmployeeIn(Body):
    employee_no: ShortText
    full_name: ShortText
    cnic: ShortText
    work_email: Text
    mobile: ShortText | None = None
    department: ShortText | None = None
    grade: ShortText | None = None
    joining_date: date | None = None
    date_of_birth: date | None = None
    gender: Literal["male", "female"] | None = None


class EmployeePatch(Body):
    work_email: Text | None = None
    department: ShortText | None = None
    grade: ShortText | None = None
    joining_date: date | None = None


class ProviderMailboxesIn(Body):
    """Either field may be left out to keep it as it is; an empty string clears it."""

    underwriting_email: Annotated[str, StringConstraints(strip_whitespace=True, max_length=254), AfterValidator(_no_control)] | None = None
    claims_email: Annotated[str, StringConstraints(strip_whitespace=True, max_length=254), AfterValidator(_no_control)] | None = None


_Mailbox = Annotated[str, StringConstraints(strip_whitespace=True, max_length=254), AfterValidator(_no_control)]


class MailboxesIn(Body):
    """Any field may be left out to keep it as it is; an empty string switches that alert off."""

    default_underwriting_email: _Mailbox | None = None
    default_claims_email: _Mailbox | None = None
    securities_email: _Mailbox | None = None
    errors_email: _Mailbox | None = None


class BrowserErrorIn(Body):
    """What failed on a person's screen. It is cleaned again on the server before anything is kept."""

    kind: str = Field(max_length=80)
    message: str = Field(max_length=1000)
    stack: str = Field(default="", max_length=4000)
    page: str = Field(max_length=300)


class SignInCodesIn(Body):
    """Whether each kind of account is asked for an emailed code. Real true or false only, so nothing is switched off by a typo."""

    employees: StrictBool
    staff: StrictBool


class PayrollScheduleIn(Body):
    """Pakistan time. The day stops at 28 so that every month has it."""

    enabled: StrictBool
    day: int = Field(ge=1, le=28)
    time: Time


class PrivilegeIn(Body):
    """One permission and its own scope: everything, or a list of companies (or providers, depending on the permission)."""

    permission: ShortText
    everything: StrictBool = False
    ids: list[UUID] = Field(default_factory=list, max_length=200)


class UserCreateIn(Body):
    username: ShortText
    email: Text
    # Either a preset (a starting template) or an explicit list of privileges, never both.
    preset: Literal["company_hr", "group_admin", "underwriter", "securities_desk", "super_admin"] | None = None
    privileges: list[PrivilegeIn] | None = Field(default=None, max_length=60)
    company_ids: list[UUID] = Field(default_factory=list, max_length=50)
    provider_ids: list[UUID] = Field(default_factory=list, max_length=20)


class UserUpdateIn(Body):
    email: Text | None = None
    is_active: StrictBool | None = None


class PrivilegesIn(Body):
    privileges: list[PrivilegeIn] = Field(max_length=60)


class CompanyIn(Body):
    code: ShortText
    name: ShortText


class CompanyPatch(Body):
    name: ShortText | None = None
    is_active: StrictBool | None = None


# ---------------------------------------------------------------- week 3: dependents, quotes, applications, plans
Answer = StrictBool | StrictInt | StrictFloat | Annotated[StrictStr, StringConstraints(max_length=500), AfterValidator(_no_control)]
Scalar = StrictBool | StrictInt | Annotated[StrictStr, StringConstraints(max_length=100), AfterValidator(_no_control)]
Name = Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,39}$")]


class DependentIn(Body):
    relation: Literal["spouse", "child", "parent"]
    full_name: ShortText
    date_of_birth: date
    id_number: ShortText | None = None


class DependentPatch(Body):
    full_name: ShortText | None = None
    date_of_birth: date | None = None
    id_number: ShortText | None = None


class QuoteIn(Body):
    plan_id: UUID
    inputs: dict[Name, Scalar] = Field(default_factory=dict, max_length=20)
    member_ids: list[UUID] = Field(default_factory=list, max_length=10)
    insured_dependent_id: UUID | None = None   # None: the plan is for the employee; else a dependent they pay for


class ApplicationIn(QuoteIn):
    frequency: Literal["monthly", "quarterly", "half_yearly", "annual"]
    insured_declaration: bool = False          # for a family purchase: the insured person knows and agrees
    answers: dict[Name, Answer] = Field(default_factory=dict, max_length=20)   # answers to the plan's own questions
    employment_id: UUID | None = None
    consent_text_version: ShortText | None = None   # sent when the employee agreed to the payroll deduction on the form


class ProductIn(Body):
    provider_id: UUID
    code: ShortText
    name: ShortText
    category: Annotated[str, StringConstraints(max_length=30)]
    pricing_strategy: Annotated[str, StringConstraints(max_length=40)]
    description: Annotated[str, StringConstraints(max_length=400), AfterValidator(_no_control)] | None = None
    icon: Annotated[str, StringConstraints(max_length=30)] | None = None


class ProductPatch(Body):
    name: ShortText | None = None
    category: Annotated[str, StringConstraints(max_length=30)] | None = None
    description: Annotated[str, StringConstraints(max_length=400), AfterValidator(_no_control)] | None = None
    icon: Annotated[str, StringConstraints(max_length=30)] | None = None
    is_active: StrictBool | None = None


class CategoryIn(Body):
    code: ShortText
    label: ShortText
    chip: Annotated[str, StringConstraints(max_length=40)] = ""
    sort_order: Annotated[int, Field(ge=0, le=10000)] = 100


class CategoryPatch(Body):
    label: ShortText | None = None
    chip: Annotated[str, StringConstraints(max_length=40)] | None = None
    sort_order: Annotated[int, Field(ge=0, le=10000)] | None = None
    is_active: StrictBool | None = None


class IconIn(Body):
    code: ShortText
    label: ShortText
    path: Annotated[str, StringConstraints(max_length=4000)]


class IconPatch(Body):
    label: ShortText
    path: Annotated[str, StringConstraints(max_length=4000)]


class PlanIn(Body):
    product_id: UUID
    code: ShortText
    name: ShortText
    description: Annotated[str, StringConstraints(max_length=1000), AfterValidator(_no_control)] | None = None
    sum_insured: Decimal | None = Field(default=None, max_digits=14, decimal_places=2)
    terms: dict[str, Any] = Field(default_factory=dict, max_length=12)
    effective_from: date | None = None


class PlanPatch(Body):
    version: StrictInt = Field(ge=1)
    name: ShortText | None = None
    description: Annotated[str, StringConstraints(max_length=1000), AfterValidator(_no_control)] | None = None
    sum_insured: Decimal | None = Field(default=None, max_digits=14, decimal_places=2)
    terms: dict[str, Any] | None = Field(default=None, max_length=12)
    is_active: StrictBool | None = None
    effective_from: date | None = None
    effective_to: date | None = None


class RateIn(Body):
    method: Literal["fixed", "percent_of_value"]
    criteria: dict[Name, StrictBool | StrictInt | Annotated[StrictStr, StringConstraints(max_length=60)]] = Field(
        default_factory=dict, max_length=6
    )
    amount: Decimal = Field(max_digits=14, decimal_places=4)


class RatesIn(Body):
    rates: list[RateIn] = Field(min_length=1, max_length=500)


class DiscountIn(Body):
    percent: Decimal = Field(max_digits=5, decimal_places=2)
    effective_from: date | None = None


# ---------------------------------------------------------------- week 4: review, issue, consent, deductions, payroll files
def _note_chars(v: str) -> str:
    if any((ord(c) < 32 and c not in "\n") or ord(c) == 127 for c in v):
        raise ValueError("contains invalid characters")
    return v


Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000), AfterValidator(_note_chars)]
Period = Annotated[str, StringConstraints(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")]


class NoteIn(Body):
    note: Note


class IssueIn(Body):
    policy_number: ShortText
    start_date: date
    end_date: date


class CancellationRequestIn(Body):
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300), AfterValidator(_no_control)]


class PolicyCancelIn(Body):
    version: StrictInt = Field(ge=1)
    effective_date: date | None = None      # from when cover stops; default: the day the employee asked, else today
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300), AfterValidator(_no_control)] | None = None


class PolicyAmend(Body):
    version: StrictInt = Field(ge=1)
    policy_number: ShortText | None = None
    start_date: date | None = None
    end_date: date | None = None


class ConsentIn(Body):
    accept: StrictBool
    text_version: ShortText

    @field_validator("accept")
    @classmethod
    def _must_accept(cls, v: bool) -> bool:
        if v is not True:
            raise ValueError("consent must be given as true")
        return v


class PeriodIn(Body):
    period: Period


class PayrollFormatIn(Body):
    code: ShortText
    name: ShortText
    is_active: StrictBool = True
    config: dict[str, Any]


class PayrollExportIn(Body):
    period: Period
    format_id: UUID


# ---------------------------------------------------------------- claims and securities (week 5)
class ClaimIn(Body):
    policy_id: UUID
    claim_type: ShortText
    incident_date: date
    description: StrictStr | None = Field(default=None, max_length=2000)
    amount_claimed: Decimal | None = Field(default=None, max_digits=14, decimal_places=2)
    details: dict[Name, Annotated[StrictStr, StringConstraints(max_length=120)]] = Field(default_factory=dict, max_length=6)


class DeathClaimIn(Body):
    """Registered by the claims team for a nominee, who cannot sign in."""
    policy_number: StrictStr = Field(min_length=1, max_length=40)
    date_of_death: date
    description: StrictStr | None = Field(default=None, max_length=2000)
    details: dict[Name, Annotated[StrictStr, StringConstraints(max_length=120)]] = Field(default_factory=dict, max_length=6)


class ClaimStatusIn(Body):
    status: ShortText
    amount: Decimal | None = Field(default=None, max_digits=14, decimal_places=2)   # approved or settled
    note: StrictStr | None = Field(default=None, max_length=1000)


class SecuritiesStatusIn(Body):
    status: ShortText
    note: StrictStr | None = Field(default=None, max_length=1000)


class ReplyIn(Body):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1000)]

    @field_validator("message")
    @classmethod
    def _plain(cls, v: str) -> str:
        if any((ord(c) < 32 and c not in "\n\t") or ord(c) == 127 for c in v):
            raise ValueError("contains invalid characters")
        return v


class ReconcileRow(Body):
    employee_no: ShortText
    policy_number: ShortText
    outcome: Literal["deducted", "failed"]


class ReconcileIn(Body):
    period: Period
    results: Annotated[list[ReconcileRow], Field(min_length=1, max_length=5000)]


class SsoExchangeIn(Body):
    code: Secret
