"""Unit tests for parse_money — Colombian peso natural-language parser."""
from agent.tools.onboarding import parse_money


def test_suffix_k():
    assert parse_money("800k") == 800_000


def test_suffix_k_uppercase():
    assert parse_money("800K") == 800_000


def test_suffix_m_integer():
    assert parse_money("2M") == 2_000_000


def test_suffix_m_decimal():
    # Regression test: "1.5M" must return 1_500_000, NOT 15_000_000.
    # Bug: the dot was stripped as a thousands separator even when it's a decimal point.
    assert parse_money("1.5M") == 1_500_000


def test_thousands_separator():
    # Dots as thousands separators in Colombian format
    assert parse_money("800.000") == 800_000


def test_large_amount_with_separators():
    assert parse_money("1.200.000") == 1_200_000


def test_currency_symbols():
    assert parse_money("$1.200.000 COP") == 1_200_000


def test_plain_integer():
    assert parse_money("1500000") == 1_500_000


def test_invalid_returns_zero():
    assert parse_money("abc") == 0


def test_empty_returns_zero():
    assert parse_money("") == 0
