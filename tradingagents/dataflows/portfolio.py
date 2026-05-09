"""Personal portfolio data vendor.

Sources the user's actual holdings + cash and formats them into context
strings the LLM can consume. Lets the trader and risk-management agents
reason about a recommendation in light of what the user already owns + how
much buying power they have for new US positions.

File-based — TradingAgents itself does not talk to any broker. Sync
positions from your broker (IBKR Flex Query, Schwab/Fidelity CSV export,
manual edit) into the two files below. Designed so a separate cron-driven
ETL repo can keep them current without coupling broker logic to this
analysis engine.

Two files, both at ``~/.tradingagents/`` by default. Override the directory
with ``TRADINGAGENTS_PORTFOLIO_DIR``, or each path individually with
``TRADINGAGENTS_POSITIONS_PATH`` / ``TRADINGAGENTS_PORTFOLIO_PATH``.

``positions.csv`` — current snapshot, IBKR-Flex-Query-style columns::

    symbol,quantity,avg_cost,currency,as_of
    NVDA,100,135.50,USD,2026-05-04
    VAS.AX,500,92.30,AUD,2026-05-04

Required columns: ``symbol``, ``quantity``, ``avg_cost``. Optional:
``currency`` (default = base_currency), ``as_of`` (informational note —
the FILE MTIME drives the staleness check, not this column). If the file
is older than 48h, summary output prepends a "data is stale, re-sync from
broker" warning so the trader knows to refresh before acting.

``portfolio.yaml`` — cash + base_currency only::

    base_currency: USD
    cash:
      USD: 5000
      AUD: 50000

Either file is independently optional. Missing both → empty-portfolio note
(does not error, agent graph still runs). Legacy ``holdings:`` block in
YAML is still tolerated as a fallback if positions.csv is missing.

Multi-currency aware — covers IBKR-style accounts holding both AUD and USD
cash and trading across ASX + US exchanges. The framework itself only
analyzes US tickers, but the trader needs to know USD buying power, which
depends on FX-convertible AUD cash (yfinance ``AUDUSD=X`` spot at runtime).
"""
from __future__ import annotations

import csv
import os
import time
from functools import lru_cache
from pathlib import Path
from typing import Annotated

import yaml
import yfinance as yf

from ._log import get_logger
from . import transactions as _tx


# Beyond this age (positions.csv mtime), summary output prepends a stale-data
# warning to the LLM context. Generous default for months-pace trading;
# override by editing this constant if you sync intra-day.
_STALE_HOURS = 48


def _portfolio_dir() -> Path:
    custom = os.getenv("TRADINGAGENTS_PORTFOLIO_DIR")
    if custom:
        return Path(custom).expanduser()
    return Path(os.path.expanduser("~")) / ".tradingagents"


def _yaml_path() -> Path:
    custom = os.getenv("TRADINGAGENTS_PORTFOLIO_PATH")
    if custom:
        return Path(custom).expanduser()
    return _portfolio_dir() / "portfolio.yaml"


def _positions_path() -> Path:
    custom = os.getenv("TRADINGAGENTS_POSITIONS_PATH")
    if custom:
        return Path(custom).expanduser()
    return _portfolio_dir() / "positions.csv"


def _normalize_cash(raw) -> dict[str, float]:
    """Parse ``cash: {USD: x, AUD: y}`` dict-by-currency."""
    if not isinstance(raw, dict):
        return {}
    return {k.upper(): float(v or 0) for k, v in raw.items() if v is not None}


def _load_yaml() -> dict:
    """Read portfolio.yaml. Required keys: cash + base_currency. Optional:
    posture (strategic intent), tax (jurisdiction context), limits (account
    bounds), holdings (legacy fallback if positions.csv is missing)."""
    log = get_logger()
    path = _yaml_path()
    blank = {
        "cash_by_ccy": {},
        "base_currency": "USD",
        "holdings": {},
        "posture": {},
        "tax": {},
        "limits": {},
        "_present": False,
    }
    if not path.exists():
        return blank
    try:
        with path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except Exception as e:
        log.warning("portfolio: failed to parse %s — %s", path, e)
        return blank
    return {
        "cash_by_ccy": _normalize_cash(data.get("cash")),
        "base_currency": (data.get("base_currency") or "USD").upper(),
        "holdings": data.get("holdings", {}) or {},
        "posture": data.get("posture") or {},
        "tax": data.get("tax") or {},
        "limits": data.get("limits") or {},
        "_present": True,
    }


def _load_positions_csv() -> tuple[dict | None, float | None]:
    """Read positions.csv → (holdings dict, file mtime).

    Returns (None, None) if file missing or unreadable. Skips zero-quantity
    rows and rows with unparseable quantity.
    """
    log = get_logger()
    path = _positions_path()
    if not path.exists():
        return None, None
    try:
        holdings: dict[str, dict] = {}
        with path.open("r", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                sym = (row.get("symbol") or "").strip().upper()
                if not sym or sym.startswith("#"):
                    continue
                try:
                    qty = float(row.get("quantity") or 0)
                except ValueError:
                    log.warning("portfolio: bad quantity for %s in positions.csv", sym)
                    continue
                if qty == 0:
                    continue
                try:
                    cost = float(row.get("avg_cost") or 0)
                except ValueError:
                    cost = 0.0
                ccy = (row.get("currency") or "").strip().upper() or None
                # purchased_on is the new explicit column; legacy as_of is
                # kept as fallback so existing positions.csv files don't break.
                purchased_on = (
                    (row.get("purchased_on") or row.get("as_of") or "").strip()
                    or None
                )
                tw_raw = (row.get("target_weight_pct") or "").strip()
                sector = (row.get("sector") or "").strip() or None
                holdings[sym] = {
                    "shares": qty,
                    "cost_basis": cost,
                    "currency": ccy,  # None → resolved to base_currency in _load_portfolio
                    "purchased_on": purchased_on,
                    "target_weight_pct": tw_raw or None,
                    "sector": sector,
                }
        return holdings, path.stat().st_mtime
    except Exception as e:
        log.warning("portfolio: failed to read %s — %s", path, e)
        return None, None


def _load_portfolio() -> dict:
    """Combine YAML (cash + base_ccy) with positions.csv (holdings).

    Source priority for holdings: positions.csv > yaml.holdings (legacy) > empty.
    Cash + base_currency always come from yaml.
    """
    log = get_logger()
    yaml_data = _load_yaml()
    csv_holdings, csv_mtime = _load_positions_csv()
    base = yaml_data["base_currency"]

    if csv_holdings is not None:
        holdings = csv_holdings
        source = "csv+yaml" if yaml_data["_present"] else "csv"
        path_note = (
            f"{_positions_path()} + {_yaml_path()}"
            if yaml_data["_present"] else str(_positions_path())
        )
    elif yaml_data["_present"] and yaml_data["holdings"]:
        holdings = yaml_data["holdings"]
        source = "yaml-legacy"
        path_note = str(_yaml_path())
    elif yaml_data["_present"]:
        holdings = {}
        source = "yaml"  # cash-only
        path_note = str(_yaml_path())
    else:
        holdings = {}
        source = "empty"
        path_note = str(_yaml_path())
        log.info("portfolio: no positions.csv or portfolio.yaml — running empty")

    # Resolve None currencies (CSV row with no currency column) to base_currency.
    for h in holdings.values():
        if h.get("currency") is None:
            h["currency"] = base

    stale_hours = None
    if csv_mtime is not None:
        age = (time.time() - csv_mtime) / 3600.0
        if age > _STALE_HOURS:
            stale_hours = age

    posture = yaml_data.get("posture") or {}
    tax = yaml_data.get("tax") or {}
    limits = yaml_data.get("limits") or {}
    # Compose-only call: returns empty signal bundle if transactions.csv
    # is missing — keeps this branch safe for first-run / no-broker users.
    signals = _tx.derive_signals(tax=tax)
    return {
        "cash_by_ccy": yaml_data["cash_by_ccy"],
        "base_currency": base,
        "holdings": holdings,
        "posture": posture,
        "tax": tax,
        "limits": limits,
        "signals": signals,
        "_path": path_note,
        "_source": source,
        "_stale_hours": stale_hours,
    }


def _stale_note(p: dict) -> str:
    """Stale-data warning prepended to summary output if positions.csv is old."""
    h = p.get("_stale_hours")
    if h is None:
        return ""
    return (
        f"> ⚠ **Portfolio data is {h/24:.1f}d stale** — positions.csv last "
        f"updated {h:.1f}h ago (threshold {_STALE_HOURS}h). Re-sync from "
        f"broker before sizing any trade off these numbers.\n\n"
    )


def _format_posture_block(p: dict) -> str:
    """Posture / phase / deposit-cadence preamble for the LLM.

    Composes a short markdown block telling the trader / PM how to
    interpret the portfolio numbers. Without this, a fresh build-out
    account looks identical to a mature single-name-concentrated one,
    and the PM tends to recommend "trim concentration" when the right
    answer is "deploy more cash into other names".
    """
    posture = p.get("posture") or {}
    deposit = (p.get("signals") or {}).get("deposit") or {}
    base = p.get("base_currency", "USD")

    if not posture and not deposit:
        return ""

    lines: list[str] = ["### Account Posture (declared / derived)"]
    if posture:
        phase = posture.get("phase")
        if phase:
            lines.append(f"- Phase: **{phase}**")
        ta = posture.get("target_allocation") or {}
        if ta:
            eq = ta.get("equity_pct")
            cs = ta.get("cash_pct")
            if eq or cs:
                lines.append(
                    f"- Target allocation: {eq or '?'}% equity / "
                    f"{cs or '?'}% cash"
                )
        if posture.get("cash_intent"):
            lines.append(f"- Cash intent: `{posture['cash_intent']}`")
        if posture.get("target_holdings"):
            lines.append(f"- Target holdings count: {posture['target_holdings']}")
        if posture.get("default_target_weight_pct"):
            lines.append(
                f"- Default per-position target weight: "
                f"{posture['default_target_weight_pct']}%"
            )
        if posture.get("max_single_name_pct"):
            lines.append(
                f"- Max single-name pct (hard cap): "
                f"{posture['max_single_name_pct']}%"
            )
        if posture.get("notes"):
            note = str(posture["notes"]).strip().replace("\n", " ")
            lines.append(f"- Notes: {note}")

    if deposit and deposit.get("total_deposited_to_date"):
        lines.append(
            f"- Total deposited to date: "
            f"~${deposit['total_deposited_to_date']:,.0f} (base ccy)"
        )
        win = deposit.get("window_days")
        if deposit.get("deposit_count_in_window", 0) > 0:
            lines.append(
                f"- Deposits in last {win}d: "
                f"~${deposit['deposits_in_window']:,.0f} across "
                f"{deposit['deposit_count_in_window']} transfers"
            )
        if deposit.get("days_since_last_deposit") is not None:
            lines.append(
                f"- Days since last deposit: "
                f"{deposit['days_since_last_deposit']} "
                f"({deposit.get('last_deposit_date', '')})"
            )

    # Decision-framing tail — explicit guidance for the LLM
    phase = (posture.get("phase") or "").lower() if posture else ""
    if phase == "build-out":
        lines.append("")
        lines.append(
            "_Account is in **BUILD-OUT** phase — single-name % of equity will "
            "look inflated until more positions are added. A fresh starter "
            "position at 15-25% of equity is *expected transitional state*, "
            "not over-concentration. The natural response is to **add other "
            "names** to dilute, not to trim the existing one. The 'too "
            "concentrated' framing applies in steady-state, not build-out._"
        )
    elif phase == "wind-down":
        lines.append("")
        lines.append(
            "_Account is in **WIND-DOWN** phase — bias is toward harvesting "
            "and reducing exposure. New BUYs need a stronger thesis bar than "
            "in steady-state._"
        )

    if base:
        pass  # base used by callers; reserved for future cash-buffer warning
    return "\n".join(lines) + "\n\n"


def _format_position_aging_block(sym: str, signals: dict) -> str:
    """Per-ticker aging + CGT countdown for get_position output."""
    aging = (signals or {}).get("aging") or {}
    cgt = (signals or {}).get("cgt") or {}
    a = aging.get(sym)
    c = cgt.get(sym)
    if not a and not c:
        return ""
    lines = ["### Position Aging & Tax"]
    if a and a.get("first_buy"):
        lines.append(
            f"- First buy: {a['first_buy']} "
            f"({a.get('age_days', '?')} days ago)"
        )
        if a.get("buy_count", 0) > 1 or a.get("sell_count", 0) > 0:
            lines.append(
                f"- Cumulative tx: {a.get('buy_count', 0)} buys / "
                f"{a.get('sell_count', 0)} sells; net {a.get('shares_net', 0):.0f} sh"
            )
    if c:
        if c.get("is_long_term"):
            lines.append(
                f"- AU CGT status: **long-term** "
                f"({c['age_days']} days held; ≥{c['lt_threshold_days']}d "
                f"qualifies for 50% discount)"
            )
        else:
            lines.append(
                f"- AU CGT countdown: **{c['days_to_long_term']} days** until "
                f"long-term threshold ({c['lt_threshold_days']}d). A SELL "
                f"today realises a *short-term* gain at full marginal rate; "
                f"a SELL after the threshold halves the taxable gain."
            )
    if a and a.get("age_days") is not None and a["age_days"] < 30:
        lines.append("")
        lines.append(
            f"_Position is **{a['age_days']} days old** — this is a fresh "
            "entry, not a mature holding. Reflexive 'trim into strength' "
            "framing is usually wrong on positions this young; the right "
            "trigger for a sell is a thesis break, not a price move._"
        )
    return "\n".join(lines) + "\n\n"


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
            "purchased_on": h.get("purchased_on") or h.get("purchased"),
            "target_weight_pct": h.get("target_weight_pct"),
            "sector": h.get("sector"),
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
    src_note = f"_Source: {p['_source']} ({p['_path']})_"
    bp = _compute_buying_power(cash_by_ccy, base)
    cash_total_base = bp["total"]
    stale = _stale_note(p)
    posture_block = _format_posture_block(p)

    if not holdings:
        if cash_total_base > 0 or cash_by_ccy:
            cash_lines = [f"  - {ccy}: ${amt:,.0f}" for ccy, amt in cash_by_ccy.items()]
            five_pct = bp["total"] * 0.05
            ten_pct = bp["total"] * 0.10
            return (
                f"{stale}"
                f"## My Portfolio (as of {curr_date or 'latest'})\n"
                f"{src_note}\n"
                f"{posture_block}"
                f"- Total portfolio value: ~${cash_total_base:,.0f} {base} "
                f"(100% cash, no holdings)\n"
                f"- Cash by currency:\n" + "\n".join(cash_lines) + "\n"
                f"- {base} buying power for US tickers:\n"
                + _format_buying_power(bp, base) + "\n\n"
                f"_No positions held. Any BUY on a US ticker opens a new "
                f"position sized out of available {base} buying power. "
                f"Foreign-currency cash requires FX conversion (broker "
                f"auto-converts at spot). Sizing matters — 5% of buying power "
                f"≈ ${five_pct:,.0f} {base}, 10% ≈ ${ten_pct:,.0f} {base}._"
            )
        return (
            f"{stale}"
            f"## My Portfolio\n"
            f"{src_note}\n"
            f"{posture_block}"
            f"_No positions or cash on file_. "
            f"Treat this analysis as a clean-slate position decision."
        )

    rows = _enrich(holdings, base)
    total_equity_base = sum((r["market_value_base"] or 0) for r in rows)
    total_cost_base = sum(_to_base(r["cost_value"], r["currency"], base) or 0 for r in rows)
    total_pnl = total_equity_base - total_cost_base
    portfolio_value = total_equity_base + cash_total_base

    out = [
        stale.rstrip() if stale else None,
        f"## My Portfolio (as of {curr_date or 'latest prices'})",
        src_note,
        posture_block.rstrip() if posture_block else None,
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
    return "\n".join(line for line in out if line is not None)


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
    src_note = f"_Source: {p['_source']} ({p['_path']})_"
    stale = _stale_note(p)
    posture_block = _format_posture_block(p)
    aging_block = _format_position_aging_block(sym, p.get("signals") or {})
    rows = _enrich(p["holdings"], base)
    pos = next((r for r in rows if r["ticker"] == sym), None)

    # Buying power should be quoted in the currency the ticker trades in
    # (e.g. NVDA → USD, VAS.AX → AUD). For a single broker account holding
    # multi-currency cash, this lets the trader see the right native total.
    target_ccy = _ticker_currency(sym, default=base)
    bp = _compute_buying_power(cash_by_ccy, target_ccy)

    total_equity_base = sum((r["market_value_base"] or 0) for r in rows)
    cash_total_base = _compute_buying_power(cash_by_ccy, base)["total"]
    portfolio_value_base = total_equity_base + cash_total_base

    if pos is None:
        return (
            f"{stale}"
            f"## My Position in {sym}\n"
            f"{src_note}\n"
            f"{posture_block}"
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
        stale.rstrip() if stale else None,
        f"## My Position in {sym} (as of {curr_date or 'latest prices'})",
        src_note,
        posture_block.rstrip() if posture_block else None,
        f"- Shares held: {pos['shares']:.0f}",
        f"- Cost basis: ${pos['cost_basis']:.2f} {pos['currency']}/share",
        f"- Last price: {last_s} {pos['currency']}",
        f"- Market value: {mv_s} {pos['currency']}",
        f"- Unrealized P&L: {pnl_s} ({pct_s})",
        f"- % of equity: {pct_eq:.1f}% | % of total portfolio: {pct_total:.1f}%",
    ]
    if pos.get("purchased_on"):
        out.append(f"- Purchased: {pos['purchased_on']}")
    if pos.get("target_weight_pct"):
        out.append(f"- Target weight: {pos['target_weight_pct']}% (declared)")
    if aging_block:
        out.append("")
        out.append(aging_block.rstrip())
    out.append(
        f"\n### {target_ccy} Buying Power (additional, for sizing a BUY-add)\n"
        + _format_buying_power(bp, target_ccy)
    )
    out.append(
        f"\n_Decision frame: any BUY here adds to an existing {pct_eq:.1f}% equity stake; "
        f"any SELL trims/closes that stake._"
    )
    return "\n".join(line for line in out if line is not None)
