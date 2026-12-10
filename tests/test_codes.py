from __future__ import annotations

import pytest

from shortener.codes import ALPHABET, generate_code, is_well_formed, keyspace


def test_generated_code_has_requested_length_and_alphabet() -> None:
    for length in (4, 7, 12):
        code = generate_code(length)
        assert len(code) == length
        assert set(code) <= set(ALPHABET)


def test_codes_are_random_not_sequential() -> None:
    codes = {generate_code(7) for _ in range(10_000)}
    assert len(codes) == 10_000  # 1e4 draws from 3.5e12: a repeat here would signal a bug


@pytest.mark.parametrize("length", [0, 3, 17])
def test_rejects_unsupported_length(length: int) -> None:
    with pytest.raises(ValueError):
        generate_code(length)


@pytest.mark.parametrize(
    ("code", "expected"),
    [("aZ3kP9x", True), ("abcd", True), ("abc", False), ("abc-def", False), ("a" * 17, False)],
)
def test_is_well_formed(code: str, expected: bool) -> None:
    assert is_well_formed(code) is expected


def test_keyspace_for_default_length() -> None:
    assert keyspace(7) == 62**7 == 3_521_614_606_208
