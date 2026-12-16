"""What an extraction cost, estimated from the token counts and a price table.

The providers bill per token and report the counts with every answer, but not the price, so the
price comes from this table. It is an estimate: cached input, batch discounts and regional uplifts
are ignored. A model missing from the table gives no cost rather than a wrong one.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

MILLION = Decimal(1_000_000)
MICRO_USD = Decimal("0.000001")


@dataclass(frozen=True)
class Price:
    """USD per million tokens. Some models charge more once the prompt is long."""

    input: Decimal
    output: Decimal
    long_from: int | None = None
    """Input tokens above which the long-prompt prices apply to the whole request."""
    long_input: Decimal | None = None
    long_output: Decimal | None = None


D = Decimal

# As of 2026-12, standard tier.
# Claude: Anthropic's model table (claude-api skill, cached 2026-11-03; platform.claude.com pricing).
# OpenAI: https://developers.openai.com/api/docs/pricing and the gpt-6-luna model page.
PRICES: dict[str, Price] = {
    "claude-haiku-5-5": Price(D("0.10"), D("0.50"), long_from=100_000, long_input=D("0.50"), long_output=D("2.50")),
    "claude-haiku-4-5": Price(D("1.00"), D("5.00")),
    "claude-sonnet-5-5": Price(D("2.00"), D("10.00")),
    "claude-sonnet-5": Price(D("2.00"), D("10.00")),
    "claude-sonnet-4-6": Price(D("3.00"), D("15.00")),
    "claude-opus-5-5": Price(D("4.00"), D("20.00")),
    "claude-opus-5": Price(D("5.00"), D("25.00")),
    "claude-opus-4-8": Price(D("5.00"), D("25.00")),
    "gpt-6-luna": Price(D("0.10"), D("0.50")),
    "gpt-6.1-terra": Price(D("1.00"), D("5.00")),
    "gpt-6.2-sol": Price(D("2.00"), D("10.00")),
}


def cost_usd(model: str | None, input_tokens: int | None, output_tokens: int | None) -> Decimal | None:
    """Estimated cost in USD to the micro-dollar; None if the model is unknown or tokens are missing."""
    price = PRICES.get(model) if model else None
    if price is None or input_tokens is None or output_tokens is None:
        return None
    per_input, per_output = price.input, price.output
    if price.long_from is not None and input_tokens > price.long_from:
        per_input, per_output = price.long_input or per_input, price.long_output or per_output
    cost = (input_tokens * per_input + output_tokens * per_output) / MILLION
    return cost.quantize(MICRO_USD, rounding=ROUND_HALF_UP)
