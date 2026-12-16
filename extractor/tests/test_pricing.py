from decimal import Decimal

from app.pricing import PRICES, cost_usd


def test_known_model() -> None:
    # 1,000 input tokens at $0.10/M plus 500 output tokens at $0.50/M.
    assert cost_usd("claude-haiku-5-5", 1000, 500) == Decimal("0.000350")


def test_long_prompts_cost_more_on_haiku() -> None:
    assert cost_usd("claude-haiku-5-5", 200_000, 1000) == Decimal("0.102500")


def test_openai_default_model_is_priced() -> None:
    assert cost_usd("gpt-6-luna", 2_000_000, 1_000_000) == Decimal("0.700000")


def test_unknown_model_or_missing_tokens_give_no_cost() -> None:
    assert cost_usd("some-new-model", 1000, 500) is None
    assert cost_usd(None, 1000, 500) is None
    assert cost_usd("claude-haiku-5-5", None, 500) is None
    assert cost_usd("claude-haiku-5-5", 1000, None) is None


def test_prices_are_decimals() -> None:
    assert all(isinstance(p.input, Decimal) and isinstance(p.output, Decimal) for p in PRICES.values())
