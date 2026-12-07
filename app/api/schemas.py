"""Request bodies. Unknown fields are refused, control characters are refused, sizes are bounded,
and booleans are strict (only true/false, never "yes" or 1)."""
from __future__ import annotations

from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictBool, StringConstraints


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


class UserCreateIn(Body):
    username: ShortText
    email: Text
    role: Literal["company_hr", "group_admin", "underwriter", "super_admin"]
    company_ids: list[UUID] = Field(default_factory=list, max_length=50)
    provider_ids: list[UUID] = Field(default_factory=list, max_length=20)


class UserUpdateIn(Body):
    email: Text | None = None
    is_active: StrictBool | None = None


class GrantsIn(Body):
    company_ids: list[UUID] = Field(default_factory=list, max_length=50)
    provider_ids: list[UUID] = Field(default_factory=list, max_length=20)


class CompanyIn(Body):
    code: ShortText
    name: ShortText
