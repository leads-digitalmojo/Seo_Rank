"""Anthropic prices (USD per 1 million tokens). The ONLY place Anthropic prices live.

docs/08 names this file; CLAUDE.md rule 9's single price file covers DataForSEO
(see docs/03). Checked 2026-12-03 against Anthropic's published model table:

    Sonnet 5.5  $2 in / $10 out, cache read $0.10
    Haiku 5.5   $0.10 in / $0.50 out up to 100K prompt tokens, $0.50 / $2.50 above
    Opus 5.5    $4 in / $20 out, cache read $0.20

Cache writes cost 1.25x the input price (5-minute cache) or 2x (1-hour cache).
Haiku 5.5's cache-read price is not published in our source, so it is charged at
the full input price: that overcounts, which is the safe side.
Thinking tokens are billed as output tokens and are included in output_tokens.
"""

from dataclasses import dataclass
from decimal import Decimal

D = Decimal
MILLION = D(1_000_000)

HAIKU_LONG_PROMPT_TOKENS = 100_000


@dataclass(frozen=True)
class ModelPrice:
    input: Decimal
    output: Decimal
    cache_read: Decimal

    @property
    def cache_write_5m(self) -> Decimal:
        return self.input * D("1.25")

    @property
    def cache_write_1h(self) -> Decimal:
        return self.input * 2


PRICES: dict[str, ModelPrice] = {
    "claude-sonnet-5-5": ModelPrice(input=D("2"), output=D("10"), cache_read=D("0.10")),
    "claude-haiku-5-5": ModelPrice(input=D("0.10"), output=D("0.50"), cache_read=D("0.10")),
    "claude-opus-5-5": ModelPrice(input=D("4"), output=D("20"), cache_read=D("0.20")),
}
HAIKU_LONG_PROMPT = ModelPrice(input=D("0.50"), output=D("2.50"), cache_read=D("0.50"))


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_write_5m_tokens: int = 0
    cache_write_1h_tokens: int = 0

    @property
    def prompt_tokens(self) -> int:
        return (
            self.input_tokens
            + self.cache_read_input_tokens
            + self.cache_write_5m_tokens
            + self.cache_write_1h_tokens
        )


def price_for(model: str, prompt_tokens: int) -> ModelPrice:
    if model not in PRICES:
        raise ValueError(f"no price for model {model!r}; add it to anthropic/pricing.py")
    if model == "claude-haiku-5-5" and prompt_tokens > HAIKU_LONG_PROMPT_TOKENS:
        return HAIKU_LONG_PROMPT
    return PRICES[model]


def cost_usd(model: str, usage: TokenUsage) -> Decimal:
    price = price_for(model, usage.prompt_tokens)
    total = (
        usage.input_tokens * price.input
        + usage.output_tokens * price.output
        + usage.cache_read_input_tokens * price.cache_read
        + usage.cache_write_5m_tokens * price.cache_write_5m
        + usage.cache_write_1h_tokens * price.cache_write_1h
    )
    return total / MILLION


def estimate_usd(model: str, prompt_chars: int, max_tokens: int) -> Decimal:
    """Upper bound before the call: about 3 characters per token (real text is nearer 4),
    every prompt token priced as a 1-hour cache write, and the full max_tokens of output."""
    prompt_tokens = prompt_chars // 3 + 1
    price = price_for(model, prompt_tokens)
    total = prompt_tokens * price.cache_write_1h + max_tokens * price.output
    return total / MILLION
