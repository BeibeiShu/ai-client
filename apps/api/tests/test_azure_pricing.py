from decimal import Decimal

import pytest

from app.core.config import Settings
from app.providers.azure_pricing import azure_token_price, estimate_azure_chat_cost


@pytest.mark.parametrize(
    ("scope", "short", "long"),
    [
        (
            "global",
            ("8.00", "0.40", "40.00", "10.00", "20.00"),
            ("16.00", "0.80", "60.00", "20.00", "40.00"),
        ),
        (
            "data_zone",
            ("9.60", "0.48", "48.00", "12.00", "24.00"),
            ("19.20", "0.96", "72.00", "24.00", "48.00"),
        ),
    ],
)
def test_gpt_63_astra_reference_rates_and_dated_deployments(scope, short, long):
    settings = Settings(database_url="", _env_file=None, azure_token_billing_scope=scope)
    for deployment in ("gpt-6.3-astra", "gpt-6.3-astra-2026-12-29", "gpt-6.3-astra-main"):
        for is_long, expected in ((False, short), (True, long)):
            rate = azure_token_price(settings, deployment, is_long)
            assert rate is not None
            assert (
                rate.input,
                rate.cached_input,
                rate.output,
                rate.cache_write_30min,
                rate.cache_write_12hr,
            ) == tuple(Decimal(value) for value in expected)


def test_gpt_63_global_short_cost_examples_and_cache_writes():
    settings = Settings(database_url="", _env_file=None, usd_to_nok=Decimal(1))
    assert estimate_azure_chat_cost(settings, "gpt-6.3-astra", 100_000, 10_000, 0) == Decimal("1.2")
    assert estimate_azure_chat_cost(settings, "gpt-6.3-astra", 100_000, 10_000, 100_000) == Decimal("0.44")
    assert estimate_azure_chat_cost(settings, "gpt-6.3-astra", 100_000, 10_000, 80_000) == Decimal("0.592")
    assert estimate_azure_chat_cost(
        settings, "gpt-6.3-astra", 100_000, 10_000, 30_000,
        cache_write_30min_tokens=20_000, cache_write_12hr_tokens=10_000,
    ) == Decimal("1.132")
    assert estimate_azure_chat_cost(
        settings, "gpt-6.3-astra", 10_000, 0, 8_000,
        cache_write_30min_tokens=8_000, cache_write_12hr_tokens=8_000,
    ) == Decimal("0.0232")


@pytest.mark.parametrize(
    ("scope", "expected_short", "expected_long"),
    [
        ("global", Decimal("1.2"), Decimal("4.952016")),
        ("data_zone", Decimal("1.44"), Decimal("5.9424192")),
    ],
)
def test_gpt_63_costs_follow_scope_and_existing_long_context_threshold(scope, expected_short, expected_long):
    settings = Settings(
        database_url="", _env_file=None, usd_to_nok=Decimal(1), azure_token_billing_scope=scope,
    )
    assert estimate_azure_chat_cost(settings, "gpt-6.3-astra", 100_000, 10_000, 0) == expected_short
    assert estimate_azure_chat_cost(settings, "gpt-6.3-astra", 272_001, 10_000, 0) == expected_long


@pytest.mark.parametrize("scope", ["global", "data_zone"])
def test_gpt_63_and_gpt_62_prices_are_independent_in_both_directions(scope):
    settings = Settings(database_url="", _env_file=None, azure_token_billing_scope=scope)
    for long_context in (False, True):
        astra_63 = azure_token_price(settings, "gpt-6.3-astra", long_context)
        astra_62 = azure_token_price(settings, "gpt-6.2-astra", long_context)
        assert astra_63 is not None and astra_62 is not None and astra_63 is not astra_62
        original_63, original_62 = astra_63.input, astra_62.input
        try:
            astra_63.input = Decimal("123.45")
            assert astra_62.input == original_62
            astra_62.input = Decimal("678.90")
            assert astra_63.input == Decimal("123.45")
        finally:
            astra_63.input = original_63
            astra_62.input = original_62


def test_gpt_62_reference_rates_remain_unchanged():
    settings = Settings(database_url="", _env_file=None)
    assert azure_token_price(settings, "gpt-6.2-astra", False).model_dump() == {
        "input": Decimal("8.00"),
        "cached_input": Decimal("0.40"),
        "output": Decimal("40.00"),
        "cache_write_30min": Decimal("10.00"),
        "cache_write_12hr": Decimal("20.00"),
    }
    assert azure_token_price(settings, "gpt-6.2-astra", True).model_dump() == {
        "input": Decimal("16.00"),
        "cached_input": Decimal("0.80"),
        "output": Decimal("60.00"),
        "cache_write_30min": Decimal("20.00"),
        "cache_write_12hr": Decimal("40.00"),
    }
    data_zone = Settings(database_url="", _env_file=None, azure_token_billing_scope="data_zone")
    assert azure_token_price(data_zone, "gpt-6.2-astra", False).model_dump() == {
        "input": Decimal("9.60"),
        "cached_input": Decimal("0.48"),
        "output": Decimal("48.00"),
        "cache_write_30min": Decimal("12.00"),
        "cache_write_12hr": Decimal("24.00"),
    }
    assert azure_token_price(data_zone, "gpt-6.2-astra", True).model_dump() == {
        "input": Decimal("19.20"),
        "cached_input": Decimal("0.96"),
        "output": Decimal("72.00"),
        "cache_write_30min": Decimal("24.00"),
        "cache_write_12hr": Decimal("48.00"),
    }


@pytest.mark.parametrize(
    ("deployment", "short", "long"),
    [
        (
            "gpt-6.1-terra", ("1", "0.05", "5", "1.25", "2.5"),
            ("2", "0.1", "7.5", "2.5", "5"),
        ),
        (
            "gpt-6-luna", ("0.1", "0.01", "0.5", "0.125", "0.25"),
            ("0.2", "0.02", "0.75", "0.25", "0.5"),
        ),
        (
            "gpt-6.1-sol", ("2", "0.1", "10", "2.5", "5"),
            ("4", "0.2", "15", "5", "10"),
        ),
        (
            "gpt-6.2-sol", ("2", "0.1", "10", "2.5", "5"),
            ("4", "0.2", "15", "5", "10"),
        ),
        (
            "gpt-6-sol", ("2", "0.2", "10", "2.5", "5"),
            ("4", "0.4", "15", "5", "10"),
        ),
        (
            "gpt-6-astra", ("10", "1", "50", "12.5", "25"),
            ("20", "2", "75", "25", "50"),
        ),
    ],
)
@pytest.mark.parametrize("scope", ["global", "data_zone"])
def test_all_standard_rates_are_explicit_for_both_scopes_and_contexts(deployment, short, long, scope):
    settings = Settings(database_url="", _env_file=None, azure_token_billing_scope=scope)
    multiplier = Decimal("1.2") if scope == "data_zone" else Decimal(1)
    for is_long, expected in ((False, short), (True, long)):
        rate = azure_token_price(settings, deployment, is_long)
        assert rate is not None
        actual = (
            rate.input, rate.cached_input, rate.output,
            rate.cache_write_30min, rate.cache_write_12hr,
        )
        assert actual == tuple(Decimal(value) * multiplier for value in expected)


@pytest.mark.parametrize(
    ("deployment", "canonical"),
    [
        ("gpt-6.1-sol-2026-12-29", "gpt-6.1-sol"),
        ("gpt-6.2-sol-main", "gpt-6.2-sol"),
        ("gpt-6-sol-deployment", "gpt-6-sol"),
        ("gpt-6-astra-2026-12-29", "gpt-6-astra"),
    ],
)
def test_standard_dated_and_deployment_suffixes_resolve_to_base_rates(deployment, canonical):
    settings = Settings(database_url="", _env_file=None)
    assert azure_token_price(settings, deployment, False) == azure_token_price(settings, canonical, False)


@pytest.mark.parametrize("deployment", ["gpt-6.1-terra", "gpt-6-luna", "gpt-6.1-sol", "gpt-6.2-sol", "gpt-6-sol", "gpt-6-astra", "gpt-6.2-astra", "gpt-6.3-astra"])
def test_each_scope_and_context_has_independent_mutable_price_records(deployment):
    global_settings = Settings(database_url="", _env_file=None)
    data_zone_settings = Settings(database_url="", _env_file=None, azure_token_billing_scope="data_zone")
    rates = [
        azure_token_price(settings, deployment, long_context)
        for settings in (global_settings, data_zone_settings)
        for long_context in (False, True)
    ]
    assert all(rate is not None for rate in rates)
    assert len({id(rate) for rate in rates}) == len(rates)
    global_short = rates[0]
    other_inputs = [rate.input for rate in rates[1:]]
    original_global_input = global_short.input
    try:
        global_short.input = Decimal("123.45")
        assert [rate.input for rate in rates[1:]] == other_inputs
    finally:
        global_short.input = original_global_input
