"""Unit tests for parse_phone — Colombian E.164 normalizer."""
from agent.tools.onboarding import parse_phone


def test_spaced_local():
    assert parse_phone("300 123 4567") == "+573001234567"


def test_no_spaces_local():
    assert parse_phone("3001234567") == "+573001234567"


def test_already_e164():
    assert parse_phone("+573001234567") == "+573001234567"


def test_strips_57_prefix():
    # 12-digit number with 57 prefix → strip the prefix, then add +57
    assert parse_phone("573001234567") == "+573001234567"


def test_strips_0057_prefix():
    assert parse_phone("00573001234567") == "+573001234567"


def test_dashes():
    assert parse_phone("300-123-4567") == "+573001234567"
