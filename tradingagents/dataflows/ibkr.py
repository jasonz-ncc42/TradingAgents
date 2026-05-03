"""Interactive Brokers data vendor — uses the `ib_async` SDK.

Reuses the same IB Gateway / TWS connection you already have for order
placement to pull historical OHLCV, fundamentals (Wisesheets/Reuters),
and news (Briefing.com / DJ / Benzinga free tier).

Connection model
----------------
- Run IB Gateway (preferred) or TWS locally with API access enabled.
- Default port: 4002 (paper Gateway) — override with IBKR_PORT.
  Live Gateway = 4001, paper TWS = 7497, live TWS = 7496.
- Singleton client with lazy connect; reconnect on disconnect.
- Single-session per IBKR account: a 2nd login to TWS/Gateway/web kills
  this connection. Use a dedicated paper account for agent dev.

Pacing
------
- Historical: ≤6 req / 2s per (contract, exchange, tickType); ≤60/10min;
  ≤50 simultaneous open requests; identical request <15s = violation.
- Global: ~50 msg/s ceiling.
- Fundamentals: slow Reuters call (~1-3s), throttle to ≥2s between calls.
- News: ~1 article/s on `reqNewsArticle`.

Pacing failures raise IBKRPacingError (caught by route_to_vendor fallback
since it inherits AlphaVantageRateLimitError).

Env vars
--------
- IBKR_HOST     default 127.0.0.1
- IBKR_PORT     default 4002 (paper Gateway)
- IBKR_CLIENT_ID default 17
"""
import os
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from typing import Annotated

import pandas as pd
from ib_async import IB, Stock, util

from .errors import VendorFallbackError


class IBKRPacingError(VendorFallbackError):
    """IBKR pacing violation — eligible for vendor fallback."""


class IBKRConnectionError(Exception):
    """IB Gateway / TWS not reachable. Not eligible for vendor fallback —
    bubbles up so user sees the connection issue clearly."""


_IB: IB | None = None


def _client() -> IB:
    global _IB
    if _IB is None or not _IB.isConnected():
        host = os.getenv("IBKR_HOST", "127.0.0.1")
        port = int(os.getenv("IBKR_PORT", "4002"))
        client_id = int(os.getenv("IBKR_CLIENT_ID", "17"))
        ib = IB()
        try:
            # readonly=True: skip openOrders/completedOrders subscription on
            # startup. Framework is purely read (data, cash, positions) so we
            # don't need order feeds — also stops Gateway from prompting to
            # disable the "Read-Only API" safety toggle.
            ib.connect(host, port, clientId=client_id, timeout=10, readonly=True)
        except Exception as e:
            raise IBKRConnectionError(
                f"Could not connect to IB Gateway/TWS at {host}:{port} "
                f"(clientId={client_id}). Is the gateway running with API enabled? "
                f"Original error: {e}"
            ) from e
        # Cold-start grace — account/contract data trickles in.
        time.sleep(1.0)
        _IB = ib
    return _IB


def _qualified_stock(symbol: str) -> Stock:
    """Return a qualified US stock contract. SMART exchange, USD."""
    ib = _client()
    contract = Stock(symbol.upper(), "SMART", "USD")
    qualified = ib.qualifyContracts(contract)
    if not qualified:
        raise ValueError(f"Could not qualify IBKR contract for symbol '{symbol}'")
    return qualified[0]


# ---------- core_stock_apis ----------

def get_stock(
    symbol: Annotated[str, "ticker symbol"],
    start_date: Annotated[str, "Start date yyyy-mm-dd"],
    end_date: Annotated[str, "End date yyyy-mm-dd"],
) -> str:
    """Daily OHLCV via reqHistoricalData."""
    ib = _client()
    contract = _qualified_stock(symbol)

    end_dt = datetime.strptime(end_date, "%Y-%m-%d")
    start_dt = datetime.strptime(start_date, "%Y-%m-%d")
    days = max((end_dt - start_dt).days, 1)
    duration = f"{days} D" if days <= 365 else f"{days // 365 + 1} Y"
    end_str = end_dt.strftime("%Y%m%d-23:59:59")

    try:
        bars = ib.reqHistoricalData(
            contract,
            endDateTime=end_str,
            durationStr=duration,
            barSizeSetting="1 day",
            whatToShow="TRADES",
            useRTH=True,
            formatDate=1,
        )
    except Exception as e:
        msg = str(e).lower()
        if "pacing" in msg or "max" in msg and "rate" in msg:
            raise IBKRPacingError(f"IBKR pacing on get_stock({symbol}): {e}") from e
        raise

    if not bars:
        return f"## No IBKR stock data for {symbol} from {start_date} to {end_date}"

    df = util.df(bars)
    return (
        f"## IBKR Stock Data for {symbol} from {start_date} to {end_date}:\n"
        + df.to_csv(index=False)
    )


# ---------- fundamental_data ----------

def _fundamental_xml(symbol: str, report_type: str) -> ET.Element | None:
    """Fetch + parse a fundamental XML report. None if no data."""
    ib = _client()
    contract = _qualified_stock(symbol)
    try:
        xml = ib.reqFundamentalData(contract, report_type)
    except Exception as e:
        msg = str(e).lower()
        if "pacing" in msg or "rate" in msg:
            raise IBKRPacingError(f"IBKR pacing on fundamentals: {e}") from e
        raise
    if not xml or not xml.strip():
        return None
    try:
        return ET.fromstring(xml)
    except ET.ParseError:
        return None


def get_fundamentals(
    ticker: Annotated[str, "ticker"],
    curr_date: Annotated[str | None, "current date yyyy-mm-dd"] = None,
) -> str:
    """Company snapshot + ratios via reqFundamentalData('ReportSnapshot' + 'ReportRatios')."""
    out = [f"# IBKR Fundamentals for {ticker.upper()} (as of {curr_date or 'latest'})"]

    snap = _fundamental_xml(ticker, "ReportSnapshot")
    if snap is not None:
        # Snapshot has a CoIDs / GeneralInfo / TextInfo / ForecastData / Ratios structure.
        out.append("\n## Company Snapshot")
        general = snap.find(".//GeneralInfo")
        if general is not None:
            for item in general.iter():
                if item.tag != "GeneralInfo" and item.text:
                    out.append(f"- {item.tag}: {item.text.strip()}")
        # Key ratios under <Ratios>
        ratios = snap.find(".//Ratios")
        if ratios is not None:
            out.append("\n### Key Ratios (snapshot)")
            for group in ratios.findall("Group"):
                gid = group.get("ID", "")
                for ratio in group.findall("Ratio"):
                    field = ratio.get("FieldName", "")
                    val = (ratio.text or "").strip()
                    if field and val:
                        out.append(f"- [{gid}] {field}: {val}")

    rat = _fundamental_xml(ticker, "ReportRatios")
    if rat is not None:
        out.append("\n## Detailed Financial Ratios")
        for group in rat.iter("Group"):
            gid = group.get("ID", "")
            for ratio in group.findall("Ratio"):
                field = ratio.get("FieldName", "")
                val = (ratio.text or "").strip()
                if field and val:
                    out.append(f"- [{gid}] {field}: {val}")

    if len(out) == 1:
        return f"## No IBKR fundamentals for {ticker}"
    return "\n".join(out)


def _financials(ticker: str, statement_code: str, freq: str, curr_date: str | None) -> str:
    """Pull financials via ReportsFinStatements XML, filter to one statement."""
    root = _fundamental_xml(ticker, "ReportsFinStatements")
    if root is None:
        return f"## No IBKR financials for {ticker}"

    # Schema: <ReportFinancialStatements>/<FinancialStatements>/<AnnualPeriods|InterimPeriods>/<FiscalPeriod>/<Statement>
    fh_freq = "AnnualPeriods" if (freq or "").lower().startswith("annual") else "InterimPeriods"
    periods_node = root.find(f".//{fh_freq}")
    if periods_node is None:
        return f"## No IBKR {fh_freq} financials for {ticker}"

    # Order periods most-recent first
    periods = sorted(
        periods_node.findall("FiscalPeriod"),
        key=lambda p: p.get("EndDate", ""),
        reverse=True,
    )
    if curr_date:
        periods = [p for p in periods if p.get("EndDate", "") <= curr_date] or periods
    if not periods:
        return f"## No IBKR {statement_code} for {ticker}"

    latest = periods[0]
    statement = None
    for s in latest.findall("Statement"):
        if s.get("Type", "") == statement_code:
            statement = s
            break
    if statement is None:
        return f"## No IBKR {statement_code} statement for {ticker} in latest period"

    name = {"BAL": "Balance Sheet", "INC": "Income Statement", "CAS": "Cash Flow"}.get(
        statement_code, statement_code
    )
    end_date = latest.get("EndDate", "?")
    out = [f"# {fh_freq.replace('Periods','')} {name} for {ticker} (period {end_date}):"]

    # Each <lineItem> has @coaCode and a number
    for line in statement.findall("lineItem"):
        coa = line.get("coaCode", "")
        val = (line.text or "").strip()
        if coa and val:
            out.append(f"- {coa}: {val}")
    return "\n".join(out)


def get_balance_sheet(
    ticker: str, freq: str = "quarterly", curr_date: str | None = None
) -> str:
    return _financials(ticker, "BAL", freq, curr_date)


def get_cashflow(
    ticker: str, freq: str = "quarterly", curr_date: str | None = None
) -> str:
    return _financials(ticker, "CAS", freq, curr_date)


def get_income_statement(
    ticker: str, freq: str = "quarterly", curr_date: str | None = None
) -> str:
    return _financials(ticker, "INC", freq, curr_date)


# ---------- news_data ----------

# Free-with-active-account providers (TWS v966+):
# - BRFG / BRFUPDN: Briefing.com Trader / Update
# - DJNL: Dow Jones News (free headlines, not real-time premium)
# Excluded: BZ (Benzinga Pro paid), BRF (Briefing Pro paid), DJ-RT (paid).
_FREE_NEWS_PROVIDERS = "BRFG+BRFUPDN+DJNL"


def get_news(
    ticker: Annotated[str, "ticker"],
    start_date: Annotated[str, "yyyy-mm-dd"],
    end_date: Annotated[str, "yyyy-mm-dd"],
) -> str:
    """Company news via reqHistoricalNews (free providers only).

    Returns headlines + bodies. Body fetch is rate-sensitive — capped to 25
    articles per call to keep within reasonable quota.
    """
    ib = _client()
    contract = _qualified_stock(ticker)

    start_str = datetime.strptime(start_date, "%Y-%m-%d").strftime("%Y-%m-%d %H:%M:%S.0")
    end_str = (
        datetime.strptime(end_date, "%Y-%m-%d") + timedelta(days=1) - timedelta(seconds=1)
    ).strftime("%Y-%m-%d %H:%M:%S.0")

    try:
        articles = ib.reqHistoricalNews(
            conId=contract.conId,
            providerCodes=_FREE_NEWS_PROVIDERS,
            startDateTime=start_str,
            endDateTime=end_str,
            totalResults=100,
        )
    except Exception as e:
        msg = str(e).lower()
        if "pacing" in msg or "rate" in msg:
            raise IBKRPacingError(f"IBKR pacing on get_news({ticker}): {e}") from e
        raise

    if not articles:
        return f"No IBKR news for {ticker} between {start_date} and {end_date}"

    out = [f"## {ticker} IBKR News (Reuters/Briefing/DJ free), {start_date} → {end_date}:"]
    for a in articles[:25]:
        out.append(f"### {a.headline} ({a.providerCode}, {a.time})")
        # Body fetch is slow — keep to 25 articles. Caller can paginate later.
        try:
            body = ib.reqNewsArticle(a.providerCode, a.articleId)
            if body and body.articleText:
                # Article bodies arrive as HTML or markdown — strip <p> wrappers minimally
                text = body.articleText.replace("<p>", "").replace("</p>", "\n")
                out.append(text[:1500])  # cap per-article body length
        except Exception:
            # If a single article body fails (e.g. provider quota), skip it.
            pass
        out.append("")
        time.sleep(0.5)  # crude pacing — 2 articles/sec
    return "\n".join(out)


# ---------- estimate_revisions (snapshot via RESC) ----------

def get_estimate_revisions(
    ticker: Annotated[str, "ticker"],
    days: Annotated[int, "lookback (informational only — RESC is a snapshot)"] = 30,
) -> str:
    """Refinitiv I/B/E/S consensus snapshot via reqFundamentalData('RESC').

    Returns current mean/high/low estimates with 7/30/90d up/down counts per
    fiscal period. NOT a full revision time series — for that, snapshot daily
    and diff yourself, or fall back to yfinance get_estimate_revisions.

    Signature matches yfinance counterpart so both can register under the
    `get_estimate_revisions` route. `days` is accepted but ignored.
    """
    _ = days  # snapshot, not windowed
    root = _fundamental_xml(ticker, "RESC")
    if root is None:
        return f"## No IBKR/Refinitiv consensus for {ticker}"

    out = [f"# IBKR/Refinitiv Estimate Consensus for {ticker.upper()} (snapshot)"]

    # RESC schema: <REST>/<Company>/<CompanyInfo>/<EPSData> | <RevenueData> per period
    for measure in ("EPS", "REVENUE"):
        section = root.find(f".//{measure}_Period")
        if section is None:
            continue
        out.append(f"\n## {measure} consensus")
        for period in section.findall("Period"):
            pid = period.get("periodType", "")
            mean = period.findtext("ConsEstimate/Mean", "")
            high = period.findtext("ConsEstimate/High", "")
            low = period.findtext("ConsEstimate/Low", "")
            n = period.findtext("ConsEstimate/NumOfEst", "")
            up7 = period.findtext("Revisions/UpRevision7Day", "")
            dn7 = period.findtext("Revisions/DownRevision7Day", "")
            up30 = period.findtext("Revisions/UpRevision30Day", "")
            dn30 = period.findtext("Revisions/DownRevision30Day", "")
            out.append(
                f"- {pid}: mean={mean} high={high} low={low} n_est={n} | "
                f"7d up/down: {up7}/{dn7} | 30d up/down: {up30}/{dn30}"
            )
    return "\n".join(out) if len(out) > 1 else f"## No IBKR consensus data for {ticker}"
