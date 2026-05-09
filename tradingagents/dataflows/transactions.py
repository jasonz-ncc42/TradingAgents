"""Personal transactions loader + derived signals.

Reads ``~/.tradingagents/transactions.csv`` (produced monthly by
``scripts/import_ibkr_statement.py``) and derives time-based context the
trader / portfolio-manager need to avoid mature-portfolio framing on a
freshly built-out account.

Three signal families:

1. **Position aging** — days since first buy per ticker. Stops the trader
   from reflexively recommending "trim" on a 3-day-old starter position.
2. **CGT countdown** — for AU jurisdiction, days until the 12-month
   long-term holding threshold flips. Material to multi-month decisions
   that ignore tax friction.
3. **Deposit cadence** — recent deposits + total invested base. Signals
   "deployment mode" (you just funded the account, you're meant to deploy
   cash, not trim equity to raise more cash).

File-based, additive — does NOT modify any upstream file. Optional: if
transactions.csv is missing, ``derive_signals`` returns an empty signal
dict and the rest of the framework runs unchanged.
"""
from __future__ import annotations

import csv
import os
from datetime import date, datetime, timedelta
from pathlib import Path

from ._log import get_logger


def _transactions_path() -> Path:
    custom = os.getenv("TRADINGAGENTS_TRANSACTIONS_PATH")
    if custom:
        return Path(custom).expanduser()
    return Path(os.path.expanduser("~")) / ".tradingagents" / "transactions.csv"


def load_transactions() -> list[dict]:
    """Read transactions.csv → list of typed-ish records, sorted by date.

    Returns an empty list if the file is missing or unreadable.
    Each record: date, symbol, action, quantity, price, currency,
    asset_class, proceeds, commission, notes — strings as-stored, with
    numeric fields parsed where present.
    """
    log = get_logger()
    path = _transactions_path()
    if not path.exists():
        return []
    out: list[dict] = []
    try:
        with path.open(encoding="utf-8") as f:
            for row in csv.DictReader(f):
                rec = {
                    "date": (row.get("date") or "").strip(),
                    "symbol": (row.get("symbol") or "").strip(),
                    "action": (row.get("action") or "").strip().lower(),
                    "quantity": _safe_float(row.get("quantity")),
                    "price": _safe_float(row.get("price")),
                    "currency": (row.get("currency") or "").strip().upper(),
                    "asset_class": (row.get("asset_class") or "").strip(),
                    "proceeds": _safe_float(row.get("proceeds")),
                    "commission": _safe_float(row.get("commission")),
                    "notes": (row.get("notes") or "").strip(),
                }
                if rec["date"]:
                    out.append(rec)
    except Exception as e:
        log.warning("transactions: failed to read %s — %s", path, e)
        return []
    out.sort(key=lambda r: r["date"])
    return out


def _safe_float(s) -> float | None:
    if s in (None, "", "-"):
        return None
    try:
        return float(str(s).replace(",", ""))
    except ValueError:
        return None


def _parse_date(s: str) -> date | None:
    """Accepts YYYY-MM-DD; returns None if unparseable."""
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        return None


def derive_position_aging(
    transactions: list[dict],
    today: date | None = None,
) -> dict[str, dict]:
    """Per-ticker: earliest buy date, days held, total shares accumulated.

    Sells reduce the shares total but do NOT reset the aging clock — for
    CGT purposes the tax lot of remaining shares is what matters, but
    this loader reports the simpler "first entry to today" because the
    trader's framing question is "how long has this thesis been
    expressed", not lot-level tax accounting.
    """
    today = today or date.today()
    out: dict[str, dict] = {}
    for r in transactions:
        sym = r["symbol"]
        if not sym or sym == "-":
            continue
        if r["action"] not in ("buy", "sell"):
            continue
        d = _parse_date(r["date"])
        if d is None:
            continue
        slot = out.setdefault(
            sym,
            {"first_buy": None, "shares_net": 0.0, "buy_count": 0, "sell_count": 0},
        )
        if r["action"] == "buy":
            slot["buy_count"] += 1
            slot["shares_net"] += r["quantity"] or 0
            if slot["first_buy"] is None or d < slot["first_buy"]:
                slot["first_buy"] = d
        else:  # sell
            slot["sell_count"] += 1
            slot["shares_net"] -= r["quantity"] or 0
    for slot in out.values():
        first = slot["first_buy"]
        slot["age_days"] = (today - first).days if first else None
        slot["first_buy"] = first.isoformat() if first else None
    return out


def derive_cgt_status(
    aging: dict[str, dict],
    tax: dict,
) -> dict[str, dict]:
    """Per-ticker AU CGT countdown.

    Returns empty dict if jurisdiction != AU (other regimes can be added
    here later). For AU: 12-month hold flips short-term to long-term and
    halves the taxable gain. The framework surfaces the *days remaining
    until the flip* so the trader can weigh tax cost into exit timing.

    Caller supplies aging keyed by today already; this function does no
    date math of its own.
    """
    if (tax.get("jurisdiction") or "").upper() != "AU":
        return {}
    threshold = int(tax.get("cgt_discount_threshold_days") or 365)
    out: dict[str, dict] = {}
    for sym, slot in aging.items():
        age = slot.get("age_days")
        if age is None:
            continue
        days_to_lt = max(0, threshold - age)
        out[sym] = {
            "age_days": age,
            "lt_threshold_days": threshold,
            "days_to_long_term": days_to_lt,
            "is_long_term": age >= threshold,
        }
    return out


def derive_deposit_cadence(
    transactions: list[dict],
    today: date | None = None,
    recency_window_days: int = 30,
) -> dict:
    """Aggregate cash-flow signals: total ever deposited, last deposit
    age, total in last N days. Signals build-out / deployment vs steady
    state without needing posture to declare it.
    """
    today = today or date.today()
    cutoff = today - timedelta(days=recency_window_days)
    total_ever = 0.0
    total_recent = 0.0
    last_deposit_date: date | None = None
    deposit_count_recent = 0
    for r in transactions:
        if r["action"] not in ("deposit", "withdrawal"):
            continue
        d = _parse_date(r["date"])
        if d is None:
            continue
        amt = r.get("proceeds") or 0
        if r["action"] == "withdrawal":
            amt = -abs(amt)
        total_ever += amt
        if d >= cutoff:
            total_recent += amt
            deposit_count_recent += 1
        if last_deposit_date is None or d > last_deposit_date:
            last_deposit_date = d
    return {
        "total_deposited_to_date": total_ever,
        "deposits_in_window": total_recent,
        "deposit_count_in_window": deposit_count_recent,
        "window_days": recency_window_days,
        "days_since_last_deposit": (
            (today - last_deposit_date).days if last_deposit_date else None
        ),
        "last_deposit_date": (
            last_deposit_date.isoformat() if last_deposit_date else None
        ),
    }


def derive_signals(
    tax: dict,
    today: date | None = None,
) -> dict:
    """One-shot: load transactions and compute all signal families.

    Output shape:
      {
        "aging":   {symbol: {first_buy, age_days, shares_net, ...}, ...},
        "cgt":     {symbol: {age_days, days_to_long_term, is_long_term}, ...},
        "deposit": {total_deposited_to_date, deposits_in_window, ...},
        "_present": True if transactions.csv was loadable else False
      }
    """
    txs = load_transactions()
    if not txs:
        return {"aging": {}, "cgt": {}, "deposit": {}, "_present": False}
    today = today or date.today()
    aging = derive_position_aging(txs, today=today)
    cgt = derive_cgt_status(aging, tax or {})
    deposit = derive_deposit_cadence(txs, today=today)
    return {
        "aging": aging,
        "cgt": cgt,
        "deposit": deposit,
        "_present": True,
    }
