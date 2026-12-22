import pytest

from app.domain.codes import clean_code
from app.domain.errors import ValidationFailed


@pytest.mark.parametrize("raw, code", [(" Gold-Plan ", "gold-plan"), ("a1", "a1"), ("x" * 40, "x" * 40)])
def test_a_code_is_trimmed_and_lowered(raw, code):
    assert clean_code(raw, "Plan") == code


@pytest.mark.parametrize("raw", ["", "a", "-ab", "a b", "a_b", "a\nb", "x" * 41, "é1"])
def test_other_codes_are_refused_by_name(raw):
    with pytest.raises(ValidationFailed, match="^Plan code must be 2 to 40"):
        clean_code(raw, "Plan")


def test_some_codes_are_shorter():
    assert clean_code("x" * 30, "Icon", longest=30)
    with pytest.raises(ValidationFailed, match="2 to 30"):
        clean_code("x" * 31, "Icon", longest=30)
