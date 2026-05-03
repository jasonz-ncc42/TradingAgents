from langchain_core.tools import tool
from typing import Annotated
from tradingagents.dataflows.interface import route_to_vendor


@tool
def get_macro_regime(
    curr_date: Annotated[str | None, "current date yyyy-mm-dd"] = None,
) -> str:
    """
    Retrieve a compact macro-regime dashboard from FRED covering yield curve,
    USD, credit spreads, inflation breakeven, oil, copper, Fed funds, and
    labor indicators. Each indicator includes latest value, YoY change, and
    a 5-year z-score for cycle positioning.

    Use this once per analysis to ground sector / asset-class decisions in
    the prevailing macro regime (e.g. inverted curve = late cycle, widening
    HY OAS = credit stress, rising USD = headwind for multinationals).

    Args:
        curr_date (str | None): Current date in yyyy-mm-dd format (informational)
    Returns:
        str: Markdown table with regime indicators + interpretation cues.
    """
    return route_to_vendor("get_macro_regime", curr_date)


@tool
def get_macro_series(
    name: Annotated[str, "indicator key, e.g. 'yc_10y3m', 'usd_broad', 'hy_oas', 'wti'"],
    start_date: Annotated[str | None, "yyyy-mm-dd; defaults to 5y back"] = None,
) -> str:
    """
    Retrieve a single FRED macro series with summary stats (latest value, YoY,
    5-year z-score, 5-year range). Use this to drill into one indicator after
    `get_macro_regime` flags it as material.

    Available keys: yc_10y3m, yc_10y2y, usd_broad, hy_oas, ig_oas, be_10y,
    wti, ffr_eff, ffr_upper, ffr_lower, cpi, unrate, umich_sentiment, copper.

    Args:
        name (str): Indicator key from the catalog above
        start_date (str | None): Optional start date yyyy-mm-dd
    Returns:
        str: Single-series report with stats.
    """
    return route_to_vendor("get_macro_series", name, start_date)
