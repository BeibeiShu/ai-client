from decimal import Decimal

from app.core.config import ContextTokenPrices, Settings, TokenPrice


def _prices(
    short: tuple[str, str | None, str], long: tuple[str, str | None, str],
) -> ContextTokenPrices:
    return ContextTokenPrices.model_validate({
        "short": dict(zip(("input", "cached_input", "output"), short, strict=True)),
        "long": dict(zip(("input", "cached_input", "output"), long, strict=True)),
    })


# USD per million tokens at the reference Standard deployment rates.
_TERRA_RATES = ("1.00", None, "5.00")
_LUNA_RATES = ("0.10", None, "0.50")
_SHARED_REFERENCE_PRICES = {
    "gpt-6.1-terra": _prices(_TERRA_RATES, _TERRA_RATES),
    "gpt-6-luna": _prices(_LUNA_RATES, _LUNA_RATES),
}
_REFERENCE_PRICES = {
    "global": {
        **_SHARED_REFERENCE_PRICES,
        "gpt-6.2-sol": _prices(("2.00", "0.10", "10.00"), ("4.00", "0.20", "15.00")),
        "gpt-6.2-astra": _prices(("8.00", "0.40", "40.00"), ("16.00", "0.80", "60.00")),
    },
    "data_zone": {
        **_SHARED_REFERENCE_PRICES,
        "gpt-6.2-sol": _prices(("2.20", "0.11", "11.00"), ("4.40", "0.22", "16.50")),
        "gpt-6.2-astra": _prices(("8.80", "0.44", "44.00"), ("17.60", "0.88", "66.00")),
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
) -> Decimal | None:
    rate = azure_token_price(settings, deployment, input_tokens > settings.azure_long_context_threshold)
    if rate is None:
        return None
    cached = min(cached_tokens, input_tokens)
    cached_rate = rate.cached_input if rate.cached_input is not None else rate.input
    usd = ((input_tokens - cached) * rate.input + cached * cached_rate + output_tokens * rate.output) / 1_000_000
    return usd * settings.usd_to_nok
