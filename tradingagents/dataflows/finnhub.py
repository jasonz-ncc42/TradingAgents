"""Finnhub data vendor.

Wraps the official `finnhub-python` SDK so it plugs into `route_to_vendor`
alongside `yfinance` and `alpha_vantage`.

Some Finnhub endpoints (`stock_candles`, `technical_indicator`) require a paid
plan for US equities — they raise `FinnhubAccessError`, which `route_to_vendor`
treats as a non-rate-limit error and surfaces to the caller. Use `yfinance` as
primary for those categories on free tier.
"""
import os
from datetime import datetime, timedelta
from typing import Annotated

import finnhub
from dateutil.relativedelta import relativedelta


class FinnhubRateLimitError(Exception):
    """Finnhub returned 429 or a quota message — eligible for vendor fallback."""


class FinnhubAccessError(Exception):
    """Finnhub returned 401/403 or a premium-required message."""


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
                "Endpoint may require a paid plan."
            ) from e
        raise


def _ymd_to_unix(date_str: str, end_of_day: bool = False) -> int:
    dt = datetime.strptime(date_str, "%Y-%m-%d")
    if end_of_day:
        dt = dt + timedelta(days=1) - timedelta(seconds=1)
    return int(dt.timestamp())


# ---------- core_stock_apis ----------

def get_stock(
    symbol: Annotated[str, "ticker symbol"],
    start_date: Annotated[str, "Start date yyyy-mm-dd"],
    end_date: Annotated[str, "End date yyyy-mm-dd"],
) -> str:
    """Daily OHLCV via stock_candles. Premium-only for US equities."""
    data = _call(
        "stock_candles",
        symbol, "D",
        _ymd_to_unix(start_date),
        _ymd_to_unix(end_date, end_of_day=True),
    )

    if not isinstance(data, dict) or data.get("s") != "ok":
        return f"## No Finnhub stock data for {symbol} from {start_date} to {end_date}"

    rows = ["Date,Open,High,Low,Close,Volume"]
    for ts, o, h, l, c, v in zip(
        data["t"], data["o"], data["h"], data["l"], data["c"], data["v"]
    ):
        date = datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
        rows.append(f"{date},{o},{h},{l},{c},{v}")
    return (
        f"## Finnhub Stock Data for {symbol} from {start_date} to {end_date}:\n"
        + "\n".join(rows)
    )


# ---------- technical_indicators ----------

_INDICATOR_MAP = {
    "rsi": ("rsi", {"timeperiod": 14}),
    "macd": ("macd", {}),
    "sma": ("sma", {"timeperiod": 20}),
    "ema": ("ema", {"timeperiod": 20}),
    "bbands": ("bbands", {"timeperiod": 20}),
    "atr": ("atr", {"timeperiod": 14}),
    "adx": ("adx", {"timeperiod": 14}),
    "stoch": ("stoch", {}),
    "cci": ("cci", {"timeperiod": 14}),
    "willr": ("willr", {"timeperiod": 14}),
}


def get_indicator(
    symbol: Annotated[str, "ticker symbol"],
    indicator: Annotated[str, "indicator name"],
    curr_date: Annotated[str, "current date yyyy-mm-dd"],
    look_back_days: Annotated[int, "lookback days"] = 30,
) -> str:
    """Technical indicator series via technical_indicator. Premium for US equities."""
    ind_key = indicator.lower()
    fh_indicator, fields = _INDICATOR_MAP.get(ind_key, (ind_key, {}))

    end_dt = datetime.strptime(curr_date, "%Y-%m-%d")
    start_dt = end_dt - timedelta(days=look_back_days)

    data = _call(
        "technical_indicator",
        symbol=symbol,
        resolution="D",
        _from=int(start_dt.timestamp()),
        to=int(end_dt.timestamp()),
        indicator=fh_indicator,
        indicator_fields=fields,
    )

    if not isinstance(data, dict) or "t" not in data or not data["t"]:
        return f"## No Finnhub indicator '{indicator}' data for {symbol}"

    series_keys = [k for k in data.keys() if k not in ("t", "c", "h", "l", "o", "v", "s")]
    rows = [",".join(["Date"] + series_keys)]
    for i, ts in enumerate(data["t"]):
        date = datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
        vals = [str(data[k][i]) if i < len(data[k]) else "" for k in series_keys]
        rows.append(f"{date}," + ",".join(vals))

    return (
        f"## Finnhub {indicator.upper()} for {symbol} "
        f"({start_dt.date()} → {end_dt.date()}):\n" + "\n".join(rows)
    )


# ---------- fundamental_data ----------

def _format_dict(d: dict, indent: int = 0) -> str:
    pad = "  " * indent
    out = []
    for k, v in d.items():
        if isinstance(v, dict):
            out.append(f"{pad}{k}:")
            out.append(_format_dict(v, indent + 1))
        elif isinstance(v, list):
            out.append(f"{pad}{k}: [{len(v)} items]")
            if v and isinstance(v[0], dict):
                for item in v[:5]:
                    out.append(_format_dict(item, indent + 1))
                    out.append(f"{pad}  ---")
        else:
            out.append(f"{pad}{k}: {v}")
    return "\n".join(out)


def get_fundamentals(
    ticker: Annotated[str, "ticker"],
    curr_date: Annotated[str | None, "current date yyyy-mm-dd"] = None,
) -> str:
    """Company basic financials (100+ ratios) via company_basic_financials."""
    data = _call("company_basic_financials", ticker, "all")
    metrics = (data or {}).get("metric", {}) if isinstance(data, dict) else {}
    if not metrics:
        return f"## No Finnhub fundamentals for {ticker}"

    lines = [f"# Finnhub Basic Financials for {ticker} (as of {curr_date or 'latest'}):"]
    for k, v in metrics.items():
        lines.append(f"- {k}: {v}")
    return "\n".join(lines)


def _financials(ticker: str, statement: str, freq: str, curr_date: str | None) -> str:
    fh_freq = "annual" if (freq or "").lower().startswith("annual") else "quarterly"
    data = _call("financials", ticker, statement, fh_freq)
    reports = (data or {}).get("financials", []) if isinstance(data, dict) else []
    if not reports:
        return f"## No Finnhub {statement.upper()} for {ticker}"

    if curr_date:
        reports = [r for r in reports if r.get("endDate", "") <= curr_date] or reports

    latest = reports[0]
    name = {"bs": "Balance Sheet", "ic": "Income Statement", "cf": "Cash Flow"}[statement]
    return (
        f"# {fh_freq} {name} for {ticker} (period {latest.get('endDate', '?')}):\n"
        + _format_dict(latest)
    )


def get_balance_sheet(
    ticker: str, freq: str = "quarterly", curr_date: str | None = None
) -> str:
    return _financials(ticker, "bs", freq, curr_date)


def get_cashflow(
    ticker: str, freq: str = "quarterly", curr_date: str | None = None
) -> str:
    return _financials(ticker, "cf", freq, curr_date)


def get_income_statement(
    ticker: str, freq: str = "quarterly", curr_date: str | None = None
) -> str:
    return _financials(ticker, "ic", freq, curr_date)


# ---------- news_data ----------

def get_news(
    ticker: Annotated[str, "ticker"],
    start_date: Annotated[str, "yyyy-mm-dd"],
    end_date: Annotated[str, "yyyy-mm-dd"],
) -> str:
    """Company news via company_news."""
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
    """Macro/market news via general_news, filtered to look-back window."""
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


def get_insider_transactions(
    ticker: Annotated[str, "ticker"],
) -> str:
    """Form-4 insider trades via stock_insider_transactions, last 90 days."""
    end = datetime.now()
    start = (end - relativedelta(days=90)).strftime("%Y-%m-%d")
    end_str = end.strftime("%Y-%m-%d")

    data = _call("stock_insider_transactions", ticker, start, end_str)
    rows = (data or {}).get("data", []) if isinstance(data, dict) else []
    if not rows:
        return f"No Finnhub insider transactions for {ticker} in the last 90 days"

    out = [f"# Finnhub Insider Transactions for {ticker} ({start} → {end_str}):"]
    for r in rows:
        out.append(
            f"### Filing {r.get('filingDate')} — {r.get('name')}\n"
            f"Transaction Date: {r.get('transactionDate')}\n"
            f"Code: {r.get('transactionCode')} | Change: {r.get('change')} | "
            f"Shares: {r.get('share')} | Price: {r.get('transactionPrice')}\n"
        )
    out.append(
        "Code S=sale, P=purchase, A=grant, M=option exercise. "
        "Negative change = reduction in holdings."
    )
    return "\n".join(out)


def get_insider_sentiment(
    ticker: Annotated[str, "ticker"],
) -> str:
    """Insider sentiment (MSPR) via stock_insider_sentiment, last 90 days."""
    end = datetime.now()
    start = (end - relativedelta(days=90)).strftime("%Y-%m-%d")
    end_str = end.strftime("%Y-%m-%d")

    data = _call("stock_insider_sentiment", ticker, start, end_str)
    rows = (data or {}).get("data", []) if isinstance(data, dict) else []
    if not rows:
        return f"No Finnhub insider sentiment for {ticker} in the last 90 days"

    out = [f"# Finnhub Insider Sentiment for {ticker} ({start} → {end_str}):"]
    for r in rows:
        out.append(
            f"### {r.get('year')}-{r.get('month'):02d}\n"
            f"Net change: {r.get('change')}\n"
            f"Monthly Share Purchase Ratio (MSPR): {r.get('mspr')}\n"
        )
    out.append(
        "Change is net buying/selling across all insiders. "
        "MSPR > 0 = net buying, < 0 = net selling."
    )
    return "\n".join(out)


# ---------- alternative_data (whale signals) ----------

def get_institutional_ownership(
    ticker: Annotated[str, "ticker"],
) -> str:
    """13F institutional holdings via institutional_ownership, last 180 days."""
    end = datetime.now()
    start = (end - relativedelta(days=180)).strftime("%Y-%m-%d")
    end_str = end.strftime("%Y-%m-%d")

    data = _call("institutional_ownership", ticker, "", _from=start, to=end_str)
    reports = (data or {}).get("data", []) if isinstance(data, dict) else []
    if not reports:
        return f"No Finnhub institutional ownership data for {ticker}"

    latest = reports[0]
    holders = latest.get("ownership", [])[:25]
    out = [
        f"# Finnhub Institutional Ownership for {ticker} "
        f"(report date {latest.get('reportDate', '?')}):",
        f"Total filers: {len(latest.get('ownership', []))}",
        "Top 25 holders:",
    ]
    for h in holders:
        out.append(
            f"- {h.get('name')}: shares={h.get('share')}, "
            f"change={h.get('change')}, portfolio %={h.get('portfolioPercent')}"
        )
    return "\n".join(out)


def get_etf_holdings(
    ticker: Annotated[str, "ETF ticker"],
    top_n: Annotated[int, "max number of holdings to return"] = 25,
) -> str:
    """Top constituent holdings of an ETF via etfs_holdings.

    Use this on ETF tickers (e.g. SOXX, QQQ, SPY) to get the underlying stocks
    and their weights so insider / whale / news tools can be drilled through to
    the largest constituents.
    """
    data = _call("etfs_holdings", ticker)
    holdings = (data or {}).get("holdings", []) if isinstance(data, dict) else []
    if not holdings:
        return f"No Finnhub holdings data for {ticker} (is it really an ETF?)"

    holdings = sorted(
        holdings,
        key=lambda h: h.get("percent") or h.get("share") or 0,
        reverse=True,
    )[:top_n]

    out = [
        f"# Finnhub ETF Holdings for {ticker} "
        f"(as of {data.get('atDate', '?')}, total {data.get('numberOfHoldings', '?')} holdings):",
        "Top constituents (sorted by weight):",
    ]
    for h in holdings:
        out.append(
            f"- {h.get('symbol', '?')} ({h.get('name', '?')}): "
            f"weight={h.get('percent')}%, shares={h.get('share')}, "
            f"value={h.get('value')}"
        )
    out.append(
        "\nFor smart-money / insider analysis on an ETF, run insider, MSPR, "
        "13F, or congressional-trading tools on the top symbols above (typically "
        "the top 5 capture the bulk of ETF behavior)."
    )
    return "\n".join(out)


def get_congressional_trading(
    ticker: Annotated[str, "ticker"],
) -> str:
    """US Congress trades via congressional_trading, last 180 days."""
    end = datetime.now()
    start = (end - relativedelta(days=180)).strftime("%Y-%m-%d")
    end_str = end.strftime("%Y-%m-%d")

    data = _call("congressional_trading", ticker, start, end_str)
    rows = (data or {}).get("data", []) if isinstance(data, dict) else []
    if not rows:
        return f"No Finnhub congressional trades for {ticker} in the last 180 days"

    out = [f"# Finnhub Congressional Trading for {ticker} ({start} → {end_str}):"]
    for r in rows:
        out.append(
            f"### {r.get('transactionDate')} — {r.get('name')} ({r.get('chamber', '?')})\n"
            f"Type: {r.get('transactionType')} | "
            f"Amount: {r.get('amountFrom')}–{r.get('amountTo')} | "
            f"Owner: {r.get('ownerType', '?')}"
        )
    return "\n".join(out)
