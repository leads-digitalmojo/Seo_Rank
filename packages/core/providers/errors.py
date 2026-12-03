"""Errors raised by the provider layer and the metering layer.

Route handlers map these to the docs/05 error codes (see apps/api/app/errors.py).
"""

from decimal import Decimal


class BudgetExceeded(Exception):
    """The call would take the org (or the whole platform) over its monthly budget.

    Raised before any provider request is made.
    """

    def __init__(
        self,
        scope: str,
        budget_usd: Decimal,
        spent_usd: Decimal,
        reserved_usd: Decimal,
        estimate_usd: Decimal,
    ) -> None:
        self.scope = scope  # "org" or "global"
        self.budget_usd = budget_usd
        self.spent_usd = spent_usd
        self.reserved_usd = reserved_usd
        self.estimate_usd = estimate_usd
        super().__init__(
            f"{scope} monthly budget ${budget_usd} would be exceeded "
            f"(spent ${spent_usd:.4f}, reserved ${reserved_usd:.4f}, this call ${estimate_usd:.4f})"
        )


class ProviderError(Exception):
    """A paid provider call failed. `code` is one of the docs/05 error codes."""

    code = "provider_error"
    status = 502

    def __init__(self, message: str, *, provider: str, detail: str | None = None) -> None:
        self.provider = provider
        self.detail = detail  # extra text for logs only; never shown to users
        super().__init__(message)


class ProviderUnavailable(ProviderError):
    """The provider's own servers failed or timed out. Try again later."""


class ProviderRateLimited(ProviderError):
    code = "rate_limited"
    status = 429


class ProviderAuthFailed(ProviderError):
    """Our credentials were rejected. An operator must fix the configuration."""


class ProviderBalanceError(ProviderError):
    """Our account at the provider has no money left, or a spending limit was hit."""


class ProviderRequestInvalid(ProviderError):
    """The provider rejected the request as malformed (usually our bug or bad input)."""

    code = "validation_error"
    status = 422


class ProviderNotConfigured(ProviderError):
    """The provider's credentials are not set in the environment."""

    status = 503
