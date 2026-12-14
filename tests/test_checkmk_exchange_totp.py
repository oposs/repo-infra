import pytest
from fakeexchange import load_exchange

exchange = load_exchange()

SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # base32 of "12345678901234567890", RFC 6238 SHA-1 seed


@pytest.mark.parametrize(
    "at,code",
    [
        (59, "287082"),
        (1111111109, "081804"),
        (1111111111, "050471"),
        (1234567890, "005924"),
        (2000000000, "279037"),
        (20000000000, "353130"),
    ],
)
def test_totp_matches_rfc_6238(at, code):
    assert exchange.totp(SECRET, at) == code


def test_totp_accepts_lower_case_spaces_and_missing_padding():
    assert exchange.totp("gezd gnbv gy3t qojq gezd gnbv gy3t qojq", 59) == "287082"


def test_the_icon_table_is_the_one_of_the_site():
    assert len(exchange.ICONS) == 25
    assert exchange.ICONS["Storage"] == 11
    assert exchange.ICONS["Power"] == 25


def test_a_secret_that_is_not_base32_is_an_exchange_error_without_the_secret():
    with pytest.raises(exchange.ExchangeError) as e:
        exchange.totp("not!base32", 59)
    assert "CHECKMK_EXCHANGE_TOTP" in str(e.value)
    assert "not!base32" not in str(e.value)


@pytest.mark.parametrize("secret", ["", "   "])
def test_an_empty_secret_is_an_exchange_error_naming_it(secret):
    with pytest.raises(exchange.ExchangeError) as e:
        exchange.totp(secret, 59)
    assert "CHECKMK_EXCHANGE_TOTP" in str(e.value)
