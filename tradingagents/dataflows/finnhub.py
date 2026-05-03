"""Finnhub data vendor — free-tier only.

Wraps the official `finnhub-python` SDK for the three endpoints where Finnhub's
free tier materially beats yfinance:

- `/company-news`        → structured news with date-range filter, 1y history
- `/news?category=...`   → macro/sector news (yfinance has no equivalent)
- `/stock/metric`        → 100+ basic financial ratios in one call

All other Finnhub endpoints (financials, insider, 13F, congressional, ETF
holdings, candles, indicators) are paid-gated on US equities and intentionally
NOT wrapped here. Use yfinance or FRED for those instead.

Free tier limit: 60 req/min. Set FINNHUB_API_KEY env var.
"""
import os
from datetime import datetime, timedelta
from typing import Annotated

import finnhub
from .errors import VendorFallbackError


class FinnhubRateLimitError(VendorFallbackError):
    """Finnhub returned 429 / quota — eligible for vendor fallback."""


class FinnhubAccessError(VendorFallbackError):
    """Finnhub returned 401/403 / paid-tier gate — fall back to next vendor.

    Common for non-US tickers on free tier (e.g. .AX, .L, .HK) where the
    company-news and basic-financials endpoints are gated.
    """


_CLIENT: finnhub.Client | None = None


def _client() -> finnhub.Client:
    global _CLIENT
    if _CLIENT is None:
        key = os.getenv("FINNHUB_API_KEY")
        if not key:
            raise ValueError("FINNHUB_API_KEY environment variable is not set.")
        _CLIENT = finnhub.Client(api_key=key)
    return _CLIENT


def _call(fn_name: str, *args, **kwargs):
    """Invoke an SDK method, normalising rate-limit and access errors."""
    try:
        return getattr(_client(), fn_name)(*args, **kwargs)
    except finnhub.FinnhubAPIException as e:
        msg = str(e)
        status = getattr(e, "status_code", None)
        if status == 429 or "429" in msg or "limit" in msg.lower():
            raise FinnhubRateLimitError(f"Finnhub rate limit on {fn_name}: {msg}") from e
        if status in (401, 403) or "access" in msg.lower() or "premium" in msg.lower():
            raise FinnhubAccessError(
                f"Finnhub access error on {fn_name} (status={status}): {msg}. "
                "Endpoint requires a paid plan."
            ) from e
        raise


# ---------- news_data ----------

def get_news(
    ticker: Annotated[str, "ticker"],
    start_date: Annotated[str, "yyyy-mm-dd"],
    end_date: Annotated[str, "yyyy-mm-dd"],
) -> str:
    """Company news via /company-news. Free tier: 1 year of history."""
    articles = _call("company_news", ticker, _from=start_date, to=end_date)
    if not articles:
        return f"No Finnhub news for {ticker} between {start_date} and {end_date}"

    out = [f"## {ticker} Finnhub News, {start_date} → {end_date}:"]
    for a in articles[:50]:
        ts = a.get("datetime", 0)
        date = datetime.fromtimestamp(ts).strftime("%Y-%m-%d") if ts else "?"
        out.append(f"### {a.get('headline', '')} (source: {a.get('source', '')}, {date})")
        if a.get("summary"):
            out.append(a["summary"])
        if a.get("url"):
            out.append(f"Link: {a['url']}")
        out.append("")
    return "\n".join(out)


def get_global_news(
    curr_date: Annotated[str, "current date yyyy-mm-dd"],
    look_back_days: Annotated[int, "lookback days"] = 7,
    limit: Annotated[int, "max articles"] = 25,
) -> str:
    """Macro/market news via /news?category=general, filtered to look-back window."""
    articles = _call("general_news", "general", min_id=0)
    if not articles:
        return f"No Finnhub global news on {curr_date}"

    cutoff_dt = datetime.strptime(curr_date, "%Y-%m-%d") - timedelta(days=look_back_days)
    cutoff_ts = int(cutoff_dt.timestamp())
    end_ts = int((datetime.strptime(curr_date, "%Y-%m-%d") + timedelta(days=1)).timestamp())

    filtered = [a for a in articles if cutoff_ts <= a.get("datetime", 0) <= end_ts]
    filtered = (filtered or articles)[:limit]

    out = [f"## Finnhub Global News for {curr_date} (look-back {look_back_days}d):"]
    for a in filtered:
        ts = a.get("datetime", 0)
        date = datetime.fromtimestamp(ts).strftime("%Y-%m-%d") if ts else "?"
        out.append(f"### {a.get('headline', '')} (source: {a.get('source', '')}, {date})")
        if a.get("summary"):
            out.append(a["summary"])
        out.append("")
    return "\n".join(out)


# ---------- fundamental_data (basic ratios snapshot) ----------

def get_fundamentals(
    ticker: Annotated[str, "ticker"],
    curr_date: Annotated[str | None, "current date yyyy-mm-dd"] = None,
) -> str:
    """Company basic financials (100+ ratios) via /stock/metric?metric=all.

    Returns a flat list of all metrics: P/E variants, beta, 52w returns,
    margins, ROE/ROA, debt ratios, growth rates, etc. Materially broader than
    yfinance `Ticker.info` for ratio coverage.
    """
    data = _call("company_basic_financials", ticker, "all")
    metrics = (data or {}).get("metric", {}) if isinstance(data, dict) else {}
    if not metrics:
        return f"## No Finnhub fundamentals for {ticker}"

    lines = [f"# Finnhub Basic Financials for {ticker} (as of {curr_date or 'latest'}):"]
    for k, v in metrics.items():
        lines.append(f"- {k}: {v}")
    return "\n".join(lines)
