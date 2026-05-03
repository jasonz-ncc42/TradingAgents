"""Personal portfolio data vendor.

Reads the user's actual holdings from ``~/.tradingagents/portfolio.yaml`` and
formats them into context strings the LLM can consume. Lets the trader and
risk-management agents reason about a recommendation in light of what the
user already owns + how much buying power they have for new US positions.

Multi-currency aware — covers IBKR-style accounts that hold both AUD and USD
cash and trade across ASX + US exchanges from a single account. The framework
itself only analyzes US tickers (per `dev` branch scope), but the trader needs
to know USD buying power, which depends on FX-convertible AUD cash.

Schema (~/.tradingagents/portfolio.yaml):

    base_currency: USD          # used for totals; default USD
    cash:                       # dict-by-currency OR legacy single number
      USD: 5000                 # native USD on the broker
      AUD: 50000                # AUD that can be FX-converted to USD
    holdings:                   # optional, omit if cash-only
      NVDA:
        shares: 100
        cost_basis: 135.50      # per share, all-in average
        currency: USD           # default = base_currency
        purchased: 2024-08-15   # optional ISO date, freeform note

Backward compatible: `cash: 25000` still works (treated as USD).

Missing file → returns an empty-portfolio note (does not error). The agent
graph still runs, the trader just gets "no positions on file" instead of
position-aware context.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Annotated

import yaml
import yfinance as yf

from ._log import get_logger


def _portfolio_path() -> Path:
    """Resolve YAML location. Override via TRADINGAGENTS_PORTFOLIO_PATH env."""
    custom = os.getenv("TRADINGAGENTS_PORTFOLIO_PATH")
    if custom:
        return Path(custom).expanduser()
    return Path(os.path.expanduser("~")) / ".tradingagents" / "portfolio.yaml"


def _normalize_cash(raw) -> dict[str, float]:
    """Accept legacy `cash: 50000` (= USD) or dict `cash: {USD: x, AUD: y}`."""
    if isinstance(raw, dict):
        return {k.upper(): float(v or 0) for k, v in raw.items() if v is not None}
    if raw is None or raw == 0:
        return {}
    return {"USD": float(raw)}  # legacy single number


def _load_portfolio() -> dict:
    """Parse the YAML. Returns an empty-shape dict if file missing/malformed."""
    log = get_logger()
    path = _portfolio_path()
    empty = {
        "cash_by_ccy": {},
        "holdings": {},
        "base_currency": "USD",
        "_path": str(path),
    }
    if not path.exists():
        log.info("portfolio: no file at %s", path)
        return empty
    try:
        with path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except Exception as e:
        log.warning("portfolio: failed to parse %s — %s", path, e)
        return empty

    return {
        "cash_by_ccy": _normalize_cash(data.get("cash")),
        "base_currency": (data.get("base_currency") or "USD").upper(),
        "holdings": data.get("holdings", {}) or {},
        "_path": str(path),
    }


@lru_cache(maxsize=64)
def _last_price(ticker: str) -> float | None:
    """Spot last close from yfinance — cached for the session."""
    try:
        info = yf.Ticker(ticker.upper()).fast_info
        price = info.get("last_price") or info.get("lastPrice") or info.get("regularMarketPrice")
        return float(price) if price is not None else None
    except Exception:
        return None


@lru_cache(maxsize=32)
def _fx_rate(from_ccy: str, to_ccy: str) -> float | None:
    """Spot FX rate via yfinance. ``AUDUSD=X`` returns 1 AUD = X USD."""
    if from_ccy == to_ccy:
        return 1.0
    try:
        info = yf.Ticker(f"{from_ccy}{to_ccy}=X").fast_info
        rate = info.get("last_price") or info.get("lastPrice") or info.get("regularMarketPrice")
        return float(rate) if rate is not None else None
    except Exception:
        return None


def _to_base(amount: float, ccy: str, base: str) -> float | None:
    if ccy == base:
        return amount
    rate = _fx_rate(ccy, base)
    return amount * rate if rate is not None else None


# Map yfinance exchange suffix → currency the listing trades in.
_EXCHANGE_CCY = {
    ".AX": "AUD", ".L": "GBP", ".HK": "HKD", ".T": "JPY",
    ".TO": "CAD", ".V": "CAD", ".SS": "CNY", ".SZ": "CNY",
    ".DE": "EUR", ".PA": "EUR", ".AS": "EUR", ".MI": "EUR",
}


def _ticker_currency(sym: str, default: str = "USD") -> str:
    """Heuristic — bare alpha = US/USD, dotted suffix → exchange-local ccy."""
    for suffix, ccy in _EXCHANGE_CCY.items():
        if sym.endswith(suffix):
            return ccy
    return "USD" if "." not in sym else default


def _enrich(holdings: dict, base: str) -> list[dict]:
    """Attach last_price + market_value + unrealized P&L per holding.

    Each holding's market_value is in its native currency; market_value_base
    is converted to the portfolio's base currency for cross-comparison.
    """
    rows = []
    for ticker, h in holdings.items():
        shares = float(h.get("shares", 0) or 0)
        cost_basis = float(h.get("cost_basis", 0) or 0)
        ccy = (h.get("currency") or base).upper()
        last = _last_price(ticker)
        market_value = (last or 0) * shares
        cost_value = cost_basis * shares
        unrl_pnl = market_value - cost_value
        unrl_pct = (unrl_pnl / cost_value * 100) if cost_value else 0.0
        rows.append({
            "ticker": ticker.upper(),
            "shares": shares,
            "cost_basis": cost_basis,
            "currency": ccy,
            "last_price": last,
            "market_value": market_value,                       # native ccy
            "market_value_base": _to_base(market_value, ccy, base),
            "cost_value": cost_value,
            "unrealized_pnl": unrl_pnl,
            "unrealized_pct": unrl_pct,
            "purchased": h.get("purchased"),
        })
    rows.sort(key=lambda r: r["market_value_base"] or 0, reverse=True)
    return rows


def _compute_buying_power(cash_by_ccy: dict[str, float], target_ccy: str) -> dict:
    """Buying power for a `target_ccy` ticker, broken down by source.

    Returns dict with: native (cash already in target_ccy), convertible (sum
    of foreign cash converted at spot FX), total, and a per-source list.
    """
    native = float(cash_by_ccy.get(target_ccy, 0) or 0)
    convertible_total = 0.0
    sources = []
    for ccy, amt in cash_by_ccy.items():
        if ccy == target_ccy:
            continue
        rate = _fx_rate(ccy, target_ccy)
        if rate is None:
            sources.append({"ccy": ccy, "amount": amt, "rate": None, "converted": None})
            continue
        converted = amt * rate
        convertible_total += converted
        sources.append({"ccy": ccy, "amount": amt, "rate": rate, "converted": converted})
    return {
        "native": native,
        "convertible": convertible_total,
        "total": native + convertible_total,
        "sources": sources,
    }


def _format_buying_power(bp: dict, target_ccy: str) -> str:
    """Pretty-print buying power dict for the LLM."""
    lines = []
    if bp["native"] > 0:
        lines.append(f"  - Native {target_ccy}: ${bp['native']:,.0f}")
    for s in bp["sources"]:
        if s["converted"] is not None:
            lines.append(
                f"  - From {s['ccy']} ${s['amount']:,.0f} × {s['rate']:.4f} "
                f"({s['ccy']}{target_ccy}=X) ≈ ${s['converted']:,.0f} {target_ccy}"
            )
        else:
            lines.append(
                f"  - From {s['ccy']} ${s['amount']:,.0f} (FX rate unavailable)"
            )
    lines.append(f"  - **Total {target_ccy} buying power: ${bp['total']:,.0f}**")
    return "\n".join(lines)


def get_portfolio_summary(
    curr_date: Annotated[str | None, "current date (informational)"] = None,
) -> str:
    """High-level portfolio dashboard for the trader / risk manager."""
    p = _load_portfolio()
    base = p["base_currency"]
    cash_by_ccy = p["cash_by_ccy"]
    holdings = p["holdings"]
    bp = _compute_buying_power(cash_by_ccy, base)
    cash_total_base = bp["total"]

    if not holdings:
        if cash_total_base > 0 or cash_by_ccy:
            cash_lines = [f"  - {ccy}: ${amt:,.0f}" for ccy, amt in cash_by_ccy.items()]
            five_pct = bp["total"] * 0.05
            ten_pct = bp["total"] * 0.10
            return (
                f"## My Portfolio (as of {curr_date or 'latest'})\n"
                f"- Total portfolio value: ~${cash_total_base:,.0f} {base} "
                f"(100% cash, no holdings)\n"
                f"- Cash by currency:\n" + "\n".join(cash_lines) + "\n"
                f"- {base} buying power for US tickers:\n"
                + _format_buying_power(bp, base) + "\n\n"
                f"_No positions held. Any BUY on a US ticker opens a new "
                f"position sized out of available {base} buying power. "
                f"Foreign-currency cash requires FX conversion (IBKR "
                f"auto-converts at spot). Sizing matters — 5% of buying power "
                f"≈ ${five_pct:,.0f} {base}, 10% ≈ ${ten_pct:,.0f} {base}._"
            )
        return (
            f"## My Portfolio\n"
            f"_No positions or cash on file at {p['_path']}_. "
            f"Treat this analysis as a clean-slate position decision."
        )

    rows = _enrich(holdings, base)
    total_equity_base = sum((r["market_value_base"] or 0) for r in rows)
    total_cost_base = sum(_to_base(r["cost_value"], r["currency"], base) or 0 for r in rows)
    total_pnl = total_equity_base - total_cost_base
    portfolio_value = total_equity_base + cash_total_base

    out = [
        f"## My Portfolio (as of {curr_date or 'latest prices'})",
        f"- Total portfolio value: ~${portfolio_value:,.0f} {base} "
        f"(equity ${total_equity_base:,.0f} + cash ${cash_total_base:,.0f})",
        f"- Equity unrealized P&L: ${total_pnl:,.0f} {base}",
        f"- Cash %: {(cash_total_base/portfolio_value*100 if portfolio_value else 0):.1f}%",
        f"- Number of holdings: {len(rows)}",
        "",
        f"### {base} Buying Power (for US tickers)",
        _format_buying_power(bp, base),
        "",
        "### Holdings (largest first, market value in base currency)",
        "| Ticker | Ccy | Shares | Cost | Last | Mkt (native) | Mkt (base) | % Equity | Unrl P&L |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        mv_base = r["market_value_base"] or 0
        pct_eq = (mv_base / total_equity_base * 100) if total_equity_base else 0
        last_s = f"${r['last_price']:,.2f}" if r["last_price"] is not None else "n/a"
        mv_n = f"${r['market_value']:,.0f}" if r["last_price"] is not None else "n/a"
        mv_b = f"${mv_base:,.0f}" if r["last_price"] is not None else "n/a"
        pnl_s = f"${r['unrealized_pnl']:,.0f} ({r['unrealized_pct']:+.1f}%)" if r["last_price"] is not None else "n/a"
        out.append(
            f"| {r['ticker']} | {r['currency']} | {r['shares']:.0f} | ${r['cost_basis']:.2f} | "
            f"{last_s} | {mv_n} | {mv_b} | {pct_eq:.1f}% | {pnl_s} |"
        )
    return "\n".join(out)


def get_position(
    ticker: Annotated[str, "ticker"],
    curr_date: Annotated[str | None, "current date (informational)"] = None,
) -> str:
    """Single-position context for the analyzed ticker.

    For US tickers this includes USD buying power (USD cash native + AUD/other
    cash converted at spot FX) so the trader can size a fresh position
    realistically.
    """
    sym = ticker.upper()
    p = _load_portfolio()
    base = p["base_currency"]
    cash_by_ccy = p["cash_by_ccy"]
    rows = _enrich(p["holdings"], base)
    pos = next((r for r in rows if r["ticker"] == sym), None)

    # Buying power should be quoted in the currency the ticker trades in
    # (e.g. NVDA → USD, VAS.AX → AUD). For a single IBKR account holding
    # multi-currency cash, this lets the trader see the right native total.
    target_ccy = _ticker_currency(sym, default=base)
    bp = _compute_buying_power(cash_by_ccy, target_ccy)

    total_equity_base = sum((r["market_value_base"] or 0) for r in rows)
    cash_total_base = _compute_buying_power(cash_by_ccy, base)["total"]
    portfolio_value_base = total_equity_base + cash_total_base

    if pos is None:
        return (
            f"## My Position in {sym}\n"
            f"_No existing position_. A BUY here would be opening a new position; "
            f"a SELL is non-applicable.\n"
            f"\n### {target_ccy} Buying Power for {sym}\n"
            + _format_buying_power(bp, target_ccy)
            + f"\n\nTotal portfolio value: ~${portfolio_value_base:,.0f} {base}."
        )

    pct_eq = ((pos["market_value_base"] or 0) / total_equity_base * 100) if total_equity_base else 0
    pct_total = ((pos["market_value_base"] or 0) / portfolio_value_base * 100) if portfolio_value_base else 0
    last_s = f"${pos['last_price']:,.2f}" if pos["last_price"] is not None else "n/a"
    mv_s = f"${pos['market_value']:,.0f}" if pos["last_price"] is not None else "n/a"
    pnl_s = f"${pos['unrealized_pnl']:,.0f}" if pos["last_price"] is not None else "n/a"
    pct_s = f"{pos['unrealized_pct']:+.1f}%" if pos["last_price"] is not None else "n/a"

    out = [
        f"## My Position in {sym} (as of {curr_date or 'latest prices'})",
        f"- Shares held: {pos['shares']:.0f}",
        f"- Cost basis: ${pos['cost_basis']:.2f} {pos['currency']}/share",
        f"- Last price: {last_s} {pos['currency']}",
        f"- Market value: {mv_s} {pos['currency']}",
        f"- Unrealized P&L: {pnl_s} ({pct_s})",
        f"- % of equity: {pct_eq:.1f}% | % of total portfolio: {pct_total:.1f}%",
    ]
    if pos.get("purchased"):
        out.append(f"- Purchased: {pos['purchased']}")
    out.append(
        f"\n### {target_ccy} Buying Power (additional, for sizing a BUY-add)\n"
        + _format_buying_power(bp, target_ccy)
    )
    out.append(
        f"\n_Decision frame: any BUY here adds to an existing {pct_eq:.1f}% equity stake; "
        f"any SELL trims/closes that stake._"
    )
    return "\n".join(out)
