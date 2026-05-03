from typing import Annotated

# Import from vendor-specific modules
from .y_finance import (
    get_YFin_data_online,
    get_stock_stats_indicators_window,
    get_fundamentals as get_yfinance_fundamentals,
    get_balance_sheet as get_yfinance_balance_sheet,
    get_cashflow as get_yfinance_cashflow,
    get_income_statement as get_yfinance_income_statement,
    get_insider_transactions as get_yfinance_insider_transactions,
    get_estimate_revisions as get_yfinance_estimate_revisions,
)
from .fred import (
    get_macro_regime as get_fred_macro_regime,
    get_macro_series as get_fred_macro_series,
)
from .finnhub import (
    get_news as get_finnhub_news,
    get_global_news as get_finnhub_global_news,
    get_fundamentals as get_finnhub_fundamentals,
)
from .portfolio import (
    get_portfolio_summary as get_personal_portfolio_summary,
    get_position as get_personal_position,
)
from .ibkr import (
    get_stock as get_ibkr_stock,
    get_fundamentals as get_ibkr_fundamentals,
    get_balance_sheet as get_ibkr_balance_sheet,
    get_cashflow as get_ibkr_cashflow,
    get_income_statement as get_ibkr_income_statement,
    get_news as get_ibkr_news,
    get_estimate_revisions as get_ibkr_estimate_revisions,
)
from .yfinance_news import get_news_yfinance, get_global_news_yfinance
from .alpha_vantage import (
    get_stock as get_alpha_vantage_stock,
    get_indicator as get_alpha_vantage_indicator,
    get_fundamentals as get_alpha_vantage_fundamentals,
    get_balance_sheet as get_alpha_vantage_balance_sheet,
    get_cashflow as get_alpha_vantage_cashflow,
    get_income_statement as get_alpha_vantage_income_statement,
    get_insider_transactions as get_alpha_vantage_insider_transactions,
    get_news as get_alpha_vantage_news,
    get_global_news as get_alpha_vantage_global_news,
)
from .alpha_vantage_common import AlphaVantageRateLimitError
from .errors import VendorFallbackError

# Configuration and routing logic
from .config import get_config
from ._log import get_logger, fmt_args


def _looks_empty(result) -> bool:
    """Heuristic: did the vendor return data, or a polite 'no data' string?

    Most vendor functions in this repo return strings like "No Finnhub news
    for X" or "Error retrieving fundamentals for Y" instead of raising.
    Also catches Alpha Vantage's `{"Error Message": ...}` / `{"Information": ...}`
    JSON envelopes returned for invalid tickers + tier-gated endpoints, plus
    near-empty JSON containers (`{}`, `{"...":[]}`).
    """
    if result is None:
        return True
    if isinstance(result, str):
        s_raw = result.strip()
        if not s_raw:
            return True
        # Trivial empty containers from JSON-returning vendors
        if s_raw in ("{}", "[]", "null"):
            return True
        s = s_raw.lower()
        for needle in (
            "no finnhub", "no ibkr", "no fred", "no alpha", "no yfin",
            "no fundamentals", "no news found", "no insider transactions",
            "no balance sheet", "no cash flow", "no income statement",
            "no data", "error retrieving", "error fetching",
            "is not set", "could not connect",
            # Alpha Vantage API-level errors return {"Error Message": ...}
            # or {"Information": ...} as JSON — flag both.
            '"error message"', '"information":',
            "invalid ticker", "invalid api call",
        ):
            if needle in s:
                return True
    return False

# Tools organized by category
TOOLS_CATEGORIES = {
    "core_stock_apis": {
        "description": "OHLCV stock price data",
        "tools": [
            "get_stock_data"
        ]
    },
    "technical_indicators": {
        "description": "Technical analysis indicators",
        "tools": [
            "get_indicators"
        ]
    },
    "fundamental_data": {
        "description": "Company fundamentals",
        "tools": [
            "get_fundamentals",
            "get_balance_sheet",
            "get_cashflow",
            "get_income_statement"
        ]
    },
    "news_data": {
        "description": "News and insider data",
        "tools": [
            "get_news",
            "get_global_news",
            "get_insider_transactions",
        ]
    },
    "estimate_revisions": {
        "description": "Analyst EPS / revenue estimate revisions and broker actions",
        "tools": [
            "get_estimate_revisions",
        ]
    },
    "macro_data": {
        "description": "Macro regime indicators (yield curve, USD, credit, inflation, oil, Fed funds, labor)",
        "tools": [
            "get_macro_regime",
            "get_macro_series",
        ]
    },
    "personal_portfolio": {
        "description": "User's personal holdings (~/.tradingagents/portfolio.yaml)",
        "tools": [
            "get_my_portfolio",
            "get_my_position",
        ]
    }
}

VENDOR_LIST = [
    "yfinance",
    "alpha_vantage",
    "fred",
    "finnhub",
    "ibkr",
    "personal",
]

# Mapping of methods to their vendor-specific implementations
VENDOR_METHODS = {
    # core_stock_apis
    "get_stock_data": {
        "alpha_vantage": get_alpha_vantage_stock,
        "yfinance": get_YFin_data_online,
        "ibkr": get_ibkr_stock,
    },
    # technical_indicators
    "get_indicators": {
        "alpha_vantage": get_alpha_vantage_indicator,
        "yfinance": get_stock_stats_indicators_window,
    },
    # fundamental_data
    "get_fundamentals": {
        "alpha_vantage": get_alpha_vantage_fundamentals,
        "yfinance": get_yfinance_fundamentals,
        "finnhub": get_finnhub_fundamentals,
        "ibkr": get_ibkr_fundamentals,
    },
    "get_balance_sheet": {
        "alpha_vantage": get_alpha_vantage_balance_sheet,
        "yfinance": get_yfinance_balance_sheet,
        "ibkr": get_ibkr_balance_sheet,
    },
    "get_cashflow": {
        "alpha_vantage": get_alpha_vantage_cashflow,
        "yfinance": get_yfinance_cashflow,
        "ibkr": get_ibkr_cashflow,
    },
    "get_income_statement": {
        "alpha_vantage": get_alpha_vantage_income_statement,
        "yfinance": get_yfinance_income_statement,
        "ibkr": get_ibkr_income_statement,
    },
    # news_data
    "get_news": {
        "alpha_vantage": get_alpha_vantage_news,
        "yfinance": get_news_yfinance,
        "finnhub": get_finnhub_news,
        "ibkr": get_ibkr_news,
    },
    "get_global_news": {
        "yfinance": get_global_news_yfinance,
        "alpha_vantage": get_alpha_vantage_global_news,
        "finnhub": get_finnhub_global_news,
    },
    "get_insider_transactions": {
        "alpha_vantage": get_alpha_vantage_insider_transactions,
        "yfinance": get_yfinance_insider_transactions,
    },
    # estimate_revisions
    "get_estimate_revisions": {
        "yfinance": get_yfinance_estimate_revisions,
        "ibkr": get_ibkr_estimate_revisions,
    },
    # macro_data
    "get_macro_regime": {
        "fred": get_fred_macro_regime,
    },
    "get_macro_series": {
        "fred": get_fred_macro_series,
    },
    # personal_portfolio
    "get_my_portfolio": {
        "personal": get_personal_portfolio_summary,
    },
    "get_my_position": {
        "personal": get_personal_position,
    },
}

def get_category_for_method(method: str) -> str:
    """Get the category that contains the specified method."""
    for category, info in TOOLS_CATEGORIES.items():
        if method in info["tools"]:
            return category
    raise ValueError(f"Method '{method}' not found in any category")

def get_vendor(category: str, method: str = None) -> str:
    """Get the configured vendor for a data category or specific tool method.
    Tool-level configuration takes precedence over category-level.
    """
    config = get_config()

    # Check tool-level configuration first (if method provided)
    if method:
        tool_vendors = config.get("tool_vendors", {})
        if method in tool_vendors:
            return tool_vendors[method]

    # Fall back to category-level configuration
    return config.get("data_vendors", {}).get(category, "default")

def route_to_vendor(method: str, *args, **kwargs):
    """Route method calls to appropriate vendor implementation with fallback support.

    Every attempt — success, empty result, rate-limit fallback, hard failure —
    is logged to ``<results_dir>/dataflows.log`` (see ``_log.py``).
    """
    log = get_logger()
    arg_repr = fmt_args(args, kwargs)
    category = get_category_for_method(method)
    vendor_config = get_vendor(category, method)
    primary_vendors = [v.strip() for v in vendor_config.split(',')]

    if method not in VENDOR_METHODS:
        log.error("%s(%s): unsupported method", method, arg_repr)
        raise ValueError(f"Method '{method}' not supported")

    # Build fallback chain: primary vendors first, then remaining available vendors
    all_available_vendors = list(VENDOR_METHODS[method].keys())
    fallback_vendors = primary_vendors.copy()
    for vendor in all_available_vendors:
        if vendor not in fallback_vendors:
            fallback_vendors.append(vendor)

    last_error: Exception | None = None
    last_empty_result = None  # Best "soft empty" we've seen — return as last resort
    last_empty_vendor: str | None = None
    attempted_vendors = [v for v in fallback_vendors if v in VENDOR_METHODS[method]]

    for idx, vendor in enumerate(attempted_vendors):
        vendor_impl = VENDOR_METHODS[method][vendor]
        impl_func = vendor_impl[0] if isinstance(vendor_impl, list) else vendor_impl
        log.info("%s(%s) via %s: dispatching", method, arg_repr, vendor)

        try:
            result = impl_func(*args, **kwargs)
        except VendorFallbackError as e:
            log.warning(
                "%s(%s) via %s: vendor unavailable — %s: %s; falling back to next vendor",
                method, arg_repr, vendor, type(e).__name__, e,
            )
            last_error = e
            continue
        except Exception as e:
            log.error(
                "%s(%s) via %s: failed — %s: %s",
                method, arg_repr, vendor, type(e).__name__, e,
                exc_info=True,
            )
            raise

        if _looks_empty(result):
            preview = (str(result)[:200] if result else "<None>").replace("\n", " ")
            # If another vendor remains, soft-fall-through (silent gap might be
            # legitimate or it might be e.g. AV swallowing an ASX ticker —
            # either way let the next vendor try).
            if idx < len(attempted_vendors) - 1:
                log.warning(
                    "%s(%s) via %s: empty/no-data — falling through to next vendor; preview: %s",
                    method, arg_repr, vendor, preview,
                )
                last_empty_result = result
                last_empty_vendor = vendor
                continue
            log.warning(
                "%s(%s) via %s: empty/no-data response (final vendor); preview: %s",
                method, arg_repr, vendor, preview,
            )
        else:
            log.info(
                "%s(%s) via %s: ok (%d chars)",
                method, arg_repr, vendor, len(str(result)),
            )
        return result

    # All vendors returned soft-empty — return the last empty so the analyst
    # gets *something* (the polite "no data" string is more useful than a
    # RuntimeError when the underlying truth is "this ticker has no insider
    # transactions" or similar).
    if last_empty_result is not None:
        log.warning(
            "%s(%s): all vendors returned empty; surfacing last (%s) result.",
            method, arg_repr, last_empty_vendor,
        )
        return last_empty_result

    log.error("%s(%s): all vendors exhausted; last_error=%r", method, arg_repr, last_error)
    raise RuntimeError(f"No available vendor for '{method}'")