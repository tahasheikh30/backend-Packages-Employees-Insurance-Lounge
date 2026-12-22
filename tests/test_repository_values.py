"""A repository method that promises an id or a count checks that it got one, so a wrong query fails here and not three layers up."""
from uuid import UUID

import pytest

from app.repositories.base import Repository


@pytest.fixture
def repo(conn) -> Repository:
    return Repository(conn)


def test_a_value_is_returned_when_it_is_what_was_asked_for(repo):
    assert repo._value(int, "SELECT count(*) FROM companies WHERE false") == 0
    assert isinstance(repo._value(UUID, "SELECT gen_random_uuid()"), UUID)


@pytest.mark.parametrize("sql", ["SELECT 'text'", "SELECT NULL", "SELECT 1 WHERE false"])
def test_a_missing_value_or_another_type_is_an_error(repo, sql):
    with pytest.raises(TypeError):
        repo._value(int, sql)


def test_an_optional_value_may_be_missing_but_not_of_another_type(repo):
    assert repo._optional(str, "SELECT NULL") is None and repo._optional(str, "SELECT 'a' WHERE false") is None
    assert repo._optional(str, "SELECT 'a'") == "a"
    with pytest.raises(TypeError):
        repo._optional(str, "SELECT 1")
