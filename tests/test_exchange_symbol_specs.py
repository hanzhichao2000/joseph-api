"""Exchange symbol specs: case normalization and pattern validation per futures exchange."""

from datetime import date

import pytest

from joseph_api import Exchange
from joseph_api.instruments import normalize_exchange_symbol, normalize_symbol_case

REFERENCE = date(2026, 12, 24)


@pytest.mark.parametrize(
    ("symbol", "exchange", "expected"),
    [
        ("si2703", Exchange.GFEX, "si2703"),
        ("SI2703", Exchange.GFEX, "si2703"),
        ("lc2703", Exchange.GFEX, "lc2703"),
        ("bc2703", Exchange.INE, "bc2703"),
        ("BC2703", Exchange.INE, "bc2703"),
        ("sc2506", Exchange.INE, "sc2506"),
        ("rb2505", Exchange.SHFE, "rb2505"),
        ("RB2505", Exchange.SHFE, "rb2505"),
        ("MA2707", Exchange.CZCE, "MA2707"),
        ("IF2506", Exchange.CFFEX, "IF2506"),
    ],
)
def test_case_normalization(symbol, exchange, expected):
    assert normalize_symbol_case(symbol, exchange) == expected
    assert normalize_exchange_symbol(symbol, exchange, REFERENCE) == expected


@pytest.mark.parametrize(
    ("symbol", "exchange"),
    [
        ("si27", Exchange.GFEX),
        ("si27031", Exchange.GFEX),
        ("rb705", Exchange.SHFE),
        ("ABC707", Exchange.CZCE),
        ("000000", Exchange.GFEX),
    ],
)
def test_pattern_violations_raise(symbol, exchange):
    with pytest.raises(ValueError, match=exchange.value):
        normalize_symbol_case(symbol, exchange)


@pytest.mark.parametrize(
    ("symbol", "reference", "expected"),
    [
        ("MA707", date(2026, 12, 4), "MA2707"),
        ("MA707", date(2027, 8, 1), "MA3707"),
        ("sr505", date(2024, 1, 15), "SR2505"),
    ],
)
def test_zhengzhou_three_digit_expansion(symbol, reference, expected):
    assert normalize_exchange_symbol(symbol, Exchange.CZCE, reference) == expected
