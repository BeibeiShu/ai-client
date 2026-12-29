from decimal import Decimal

from app.core.config import ContextTokenPrices, Settings, TokenPrice


def _prices(
    short: tuple[str, str, str, str, str],
    long: tuple[str, str, str, str, str],
) -> ContextTokenPrices:
    fields = ("input", "cached_input", "output", "cache_write_30min", "cache_write_12hr")
    return ContextTokenPrices.model_validate({
        "short": dict(zip(fields, short, strict=True)),
        "long": dict(zip(fields, long, strict=True)),
    })


# USD per million tokens at the reference deployment rates.
_REFERENCE_PRICES = {
    "global": {
        "gpt-6.1-terra": _prices(
            ("1.00", "0.05", "5.00", "1.25", "2.50"),
            ("2.00", "0.10", "7.50", "2.50", "5.00"),
        ),
        "gpt-6-luna": _prices(
            ("0.10", "0.01", "0.50", "0.125", "0.25"),
            ("0.20", "0.02", "0.75", "0.25", "0.50"),
        ),
        "gpt-6.1-sol": _prices(
            ("2.00", "0.10", "10.00", "2.50", "5.00"),
            ("4.00", "0.20", "15.00", "5.00", "10.00"),
        ),
        "gpt-6.2-sol": _prices(
            ("2.00", "0.10", "10.00", "2.50", "5.00"),
            ("4.00", "0.20", "15.00", "5.00", "10.00"),
        ),
        "gpt-6-sol": _prices(
            ("2.00", "0.20", "10.00", "2.50", "5.00"),
            ("4.00", "0.40", "15.00", "5.00", "10.00"),
        ),
        "gpt-6-astra": _prices(
            ("10.00", "1.00", "50.00", "12.50", "25.00"),
            ("20.00", "2.00", "75.00", "25.00", "50.00"),
        ),
        "gpt-6.2-astra": _prices(
            ("8.00", "0.40", "40.00", "10.00", "20.00"),
            ("16.00", "0.80", "60.00", "20.00", "40.00"),
        ),
        "gpt-6.3-astra": _prices(
            ("8.00", "0.40", "40.00", "10.00", "20.00"),
            ("16.00", "0.80", "60.00", "20.00", "40.00"),
        ),
    },
    "data_zone": {
        "gpt-6.1-terra": _prices(
            ("1.20", "0.06", "6.00", "1.50", "3.00"),
            ("2.40", "0.12", "9.00", "3.00", "6.00"),
        ),
        "gpt-6-luna": _prices(
            ("0.12", "0.012", "0.60", "0.150", "0.30"),
            ("0.24", "0.024", "0.90", "0.30", "0.60"),
        ),
        "gpt-6.1-sol": _prices(
            ("2.40", "0.12", "12.00", "3.00", "6.00"),
            ("4.80", "0.24", "18.00", "6.00", "12.00"),
        ),
        "gpt-6.2-sol": _prices(
            ("2.40", "0.12", "12.00", "3.00", "6.00"),
            ("4.80", "0.24", "18.00", "6.00", "12.00"),
        ),
        "gpt-6-sol": _prices(
            ("2.40", "0.24", "12.00", "3.00", "6.00"),
            ("4.80", "0.48", "18.00", "6.00", "12.00"),
        ),
        "gpt-6-astra": _prices(
            ("12.00", "1.20", "60.00", "15.00", "30.00"),
            ("24.00", "2.40", "90.00", "30.00", "60.00"),
        ),
        "gpt-6.2-astra": _prices(
            ("9.60", "0.48", "48.00", "12.00", "24.00"),
            ("19.20", "0.96", "72.00", "24.00", "48.00"),
        ),
        "gpt-6.3-astra": _prices(
            ("9.60", "0.48", "48.00", "12.00", "24.00"),
            ("19.20", "0.96", "72.00", "24.00", "48.00"),
        ),
    },
}


def azure_token_price(settings: Settings, deployment: str, long_context: bool) -> TokenPrice | None:
    if deployment == "gpt-6.2-luna":
        deployment = "gpt-6-luna"
    prices = settings.azure_token_prices_usd_per_million.get(deployment)
    if prices is None:
        for model, reference in _REFERENCE_PRICES[settings.azure_token_billing_scope].items():
            if deployment == model or deployment.startswith(f"{model}-"):
                prices = reference
                break
    if prices is None:
        return None
    return prices.long if long_context else prices.short


def estimate_azure_chat_cost(
    settings: Settings, deployment: str, input_tokens: int, output_tokens: int, cached_tokens: int,
    cache_write_30min_tokens: int = 0, cache_write_12hr_tokens: int = 0,
) -> Decimal | None:
    rate = azure_token_price(settings, deployment, input_tokens > settings.azure_long_context_threshold)
    if rate is None:
        return None
    total_input = max(0, input_tokens)
    cached = min(max(0, cached_tokens), total_input)
    remaining = total_input - cached
    cache_write_30min = min(max(0, cache_write_30min_tokens), remaining)
    remaining -= cache_write_30min
    cache_write_12hr = min(max(0, cache_write_12hr_tokens), remaining)
    cached_rate = rate.cached_input if rate.cached_input is not None else rate.input
    write_30min_rate = rate.cache_write_30min if rate.cache_write_30min is not None else rate.input
    write_12hr_rate = rate.cache_write_12hr if rate.cache_write_12hr is not None else rate.input
    uncached = total_input - cached - cache_write_30min - cache_write_12hr
    usd = (
        uncached * rate.input + cached * cached_rate
        + cache_write_30min * write_30min_rate + cache_write_12hr * write_12hr_rate
        + max(0, output_tokens) * rate.output
    ) / 1_000_000
    return usd * settings.usd_to_nok
