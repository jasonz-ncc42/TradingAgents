"""Shared exception hierarchy for the dataflows layer.

`VendorFallbackError` is the base class for any vendor-side condition that
means "this vendor cannot serve this request — let the router try the next
one in the fallback chain". Both rate-limit and access/tier-gate errors
qualify. Connection errors do NOT — those are user-config problems and
should bubble visibly so the user fixes them.
"""


class VendorFallbackError(Exception):
    """Vendor said no in a way that should trigger fallback to the next vendor.

    Concrete subclasses:
      - AlphaVantageRateLimitError   (alpha_vantage_common)
      - FinnhubRateLimitError        (finnhub)
      - FinnhubAccessError           (finnhub — 401/403 / paid-tier gate)
      - IBKRPacingError              (ibkr — historical-data pacing)
    """
