#!/usr/bin/env python3
"""Import an IBKR Activity Statement CSV into ~/.tradingagents/.

Activity Statement is exported monthly from IBKR Desktop:
    Statements → Activity Statement → Period: MTD or 1M → Download CSV

It is a multi-section CSV. This script reads the relevant sections and:

  • Open Positions       → overwrites ~/.tradingagents/positions.csv
  • Cash Report (per ccy)→ prints suggested portfolio.yaml cash block
                           (does NOT auto-edit the yaml — preserves your
                            hand-written posture / notes comments)
  • Trades + Deposits    → appends to ~/.tradingagents/transactions.csv
                           (creates if missing; deduplicates by composite key)

Forex trades (auto-FX conversion legs) are intentionally skipped — they're
broker-side mechanics, not user decisions.

Usage:
    python scripts/import_ibkr_statement.py ~/Downloads/2026-05-Statement.csv
    python scripts/import_ibkr_statement.py --dry-run  ~/Downloads/...csv

Idempotent — re-running on the same input produces the same output.
"""
from __future__ import annotations

import argparse
import csv
import sys
from collections import defaultdict
from pathlib import Path

HOME_DIR = Path.home() / ".tradingagents"
TX_COLUMNS = [
    "date", "symbol", "action", "quantity", "price",
    "currency", "asset_class", "proceeds", "commission", "notes",
]


# ---------- parsing ----------

def parse_sections(csv_path: Path) -> dict[str, list[dict]]:
    """IBKR multi-section CSV → {section_name: [dict-per-row]}.

    Each section starts with a Header row defining its columns; subsequent
    Data / SubTotal / Total rows carry values keyed by those columns.
    A `_type` field is preserved so callers can filter Total rows etc.
    """
    sections: dict[str, list[dict]] = defaultdict(list)
    headers_by_section: dict[str, list[str]] = {}

    with csv_path.open(encoding="utf-8-sig") as f:
        for raw in csv.reader(f):
            if len(raw) < 3:
                continue
            section, row_type, *rest = raw
            if row_type == "Header":
                headers_by_section[section] = rest
            elif row_type in ("Data", "SubTotal", "Total"):
                cols = headers_by_section.get(section)
                if not cols:
                    continue
                rec = dict(zip(cols, rest))
                rec["_type"] = row_type
                sections[section].append(rec)
    return sections


# ---------- extractors ----------

def extract_open_positions(sections: dict) -> list[dict]:
    """[Open Positions section] → list of holdings with cost / market.

    DataDiscriminator distinguishes Summary (per-symbol roll-up) vs Lot
    (individual tax lots). We take Summary only — positions.csv schema is
    one row per ticker.
    """
    rows = sections.get("Open Positions", [])
    out = []
    for r in rows:
        if r.get("_type") != "Data":
            continue
        if r.get("DataDiscriminator") != "Summary":
            continue
        if r.get("Asset Category") not in ("Stocks", "ETFs"):
            continue
        out.append({
            "symbol": r["Symbol"].strip(),
            "quantity": float(r["Quantity"].replace(",", "")),
            "avg_cost": float(r["Cost Price"]),
            "currency": r["Currency"].strip().upper(),
        })
    return out


def extract_purchase_dates(sections: dict) -> dict[str, str]:
    """[Trades section] → {symbol: earliest_purchase_date YYYY-MM-DD}.

    Used to populate the as_of column with each position's actual entry
    date rather than the report-period end. If a position was added to
    in multiple tranches, the earliest date wins (representative of the
    initial conviction call).
    """
    out: dict[str, str] = {}
    for r in sections.get("Trades", []):
        if r.get("_type") != "Data" or r.get("DataDiscriminator") != "Order":
            continue
        if r.get("Asset Category") not in ("Stocks", "ETFs"):
            continue
        sym = r.get("Symbol", "").strip()
        date_str = r.get("Date/Time", "").split(",")[0].strip()
        if not sym or not date_str:
            continue
        if sym not in out or date_str < out[sym]:
            out[sym] = date_str
    return out


def extract_cash_by_currency(sections: dict) -> dict[str, float]:
    """[Cash Report] → {currency: ending_cash}, skipping Base Currency Summary."""
    out: dict[str, float] = {}
    for r in sections.get("Cash Report", []):
        if r.get("_type") != "Data":
            continue
        if r.get("Currency Summary") != "Ending Cash":
            continue
        ccy = r.get("Currency", "").strip()
        if not ccy or ccy == "Base Currency Summary":
            continue
        try:
            out[ccy] = float(r.get("Total", "0"))
        except (ValueError, TypeError):
            continue
    return out


def extract_trades(sections: dict) -> list[dict]:
    """[Trades section] → list of stock buys/sells (forex skipped)."""
    out: list[dict] = []
    for r in sections.get("Trades", []):
        if r.get("_type") != "Data" or r.get("DataDiscriminator") != "Order":
            continue
        if r.get("Asset Category") not in ("Stocks", "ETFs"):
            continue
        try:
            qty_signed = float(r.get("Quantity", "0").replace(",", ""))
        except ValueError:
            continue
        date_str = r.get("Date/Time", "").split(",")[0].strip()
        out.append({
            "date": date_str,
            "symbol": r.get("Symbol", "").strip(),
            "action": "buy" if qty_signed > 0 else "sell",
            "quantity": abs(qty_signed),
            "price": _safe_float(r.get("T. Price")),
            "currency": r.get("Currency", "").strip().upper(),
            "asset_class": r.get("Asset Category", "").strip(),
            "proceeds": _safe_float(r.get("Proceeds")),
            "commission": _safe_float(r.get("Comm/Fee") or r.get("Comm in AUD")),
            "notes": "",
        })
    return out


def extract_deposits_withdrawals(sections: dict) -> list[dict]:
    """[Deposits & Withdrawals section] → list of cash flow rows."""
    out: list[dict] = []
    for r in sections.get("Deposits & Withdrawals", []):
        if r.get("_type") != "Data":
            continue
        ccy = r.get("Currency", "").strip()
        if not ccy or ccy == "Total":
            continue
        try:
            amt = float(r.get("Amount", "0"))
        except ValueError:
            continue
        out.append({
            "date": r.get("Settle Date", "").strip(),
            "symbol": "-",
            "action": "deposit" if amt >= 0 else "withdrawal",
            "quantity": "",
            "price": "",
            "currency": ccy,
            "asset_class": "Cash",
            "proceeds": amt,
            "commission": 0,
            "notes": r.get("Description", "").strip(),
        })
    return out


def _safe_float(s) -> float:
    try:
        return float(str(s).replace(",", "")) if s not in (None, "") else 0.0
    except ValueError:
        return 0.0


# ---------- writers ----------

def write_positions_csv(
    holdings: list[dict],
    purchase_dates: dict[str, str],
    out_path: Path,
    dry_run: bool,
) -> None:
    """Overwrite positions.csv. Schema matches portfolio.py expectations."""
    lines = ["symbol,quantity,avg_cost,currency,as_of"]
    for h in holdings:
        sym = h["symbol"]
        qty = h["quantity"]
        qty_str = str(int(qty)) if qty == int(qty) else f"{qty:g}"
        lines.append(
            f"{sym},{qty_str},{h['avg_cost']:.4f},{h['currency']},"
            f"{purchase_dates.get(sym, '')}"
        )
    content = "\n".join(lines) + "\n"

    if dry_run:
        print(f"\n[dry-run] would overwrite {out_path}:")
        print(content)
    else:
        out_path.write_text(content, encoding="utf-8")
        print(f"✓ wrote {out_path}  ({len(holdings)} positions)")


def update_transactions_csv(
    new_records: list[dict],
    out_path: Path,
    dry_run: bool,
) -> None:
    """Append-only with composite-key dedup.

    Key = (date, symbol, action, quantity, price). If an Activity Statement
    is re-imported with overlapping period, duplicate rows are silently
    skipped — the file accumulates the union over time.
    """
    existing_keys: set[tuple] = set()
    existing_lines: list[str] = []
    if out_path.exists():
        with out_path.open(encoding="utf-8") as f:
            for i, raw in enumerate(f):
                line = raw.rstrip("\n")
                existing_lines.append(line)
                if i == 0:
                    continue
                cells = next(csv.reader([line]), [])
                if len(cells) >= 5:
                    existing_keys.add(tuple(cells[:5]))
    else:
        existing_lines.append(",".join(TX_COLUMNS))

    added = 0
    for r in sorted(new_records, key=lambda x: x["date"]):
        cells = [str(r.get(c, "")) for c in TX_COLUMNS]
        key = tuple(cells[:5])
        if key in existing_keys:
            continue
        existing_keys.add(key)
        # Re-encode through csv to handle any commas/quotes in notes
        from io import StringIO
        buf = StringIO()
        csv.writer(buf).writerow(cells)
        existing_lines.append(buf.getvalue().rstrip("\r\n"))
        added += 1

    content = "\n".join(existing_lines) + "\n"

    if dry_run:
        print(f"\n[dry-run] would write {out_path}  (+{added} new):")
        if added:
            print("\n".join(existing_lines[-added:]))
    else:
        out_path.write_text(content, encoding="utf-8")
        print(
            f"✓ wrote {out_path}  (+{added} new, "
            f"{len(existing_lines) - 1} total rows)"
        )


def print_yaml_cash_suggestion(cash: dict[str, float]) -> None:
    """Print cash block to copy into portfolio.yaml. Tiny FX-residue rounded to 0."""
    print("\n--- portfolio.yaml cash block (copy / merge by hand) ---")
    print("cash:")
    for ccy, amt in cash.items():
        rounded = round(amt, 2)
        if abs(rounded) < 0.01:
            rounded = 0
            note = "  # FX-residue rounded to 0"
        else:
            note = ""
        print(f"  {ccy}: {int(rounded) if rounded == int(rounded) else rounded}{note}")
    print("--- end ---\n")


# ---------- main ----------

def main() -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("statement_csv", type=Path, help="path to IBKR Activity Statement CSV")
    p.add_argument("--dry-run", action="store_true", help="parse + print, don't write")
    p.add_argument("--home-dir", type=Path, default=HOME_DIR,
                   help=f"override target dir (default: {HOME_DIR})")
    p.add_argument("--no-transactions", action="store_true",
                   help="skip transactions.csv update")
    args = p.parse_args()

    if not args.statement_csv.exists():
        print(f"error: {args.statement_csv} not found", file=sys.stderr)
        return 1

    args.home_dir.mkdir(parents=True, exist_ok=True)

    sections = parse_sections(args.statement_csv)
    if "Open Positions" not in sections and "Cash Report" not in sections:
        print(
            "error: not an IBKR Activity Statement "
            "(missing Open Positions / Cash Report sections)",
            file=sys.stderr,
        )
        return 1
    print(f"parsed {len(sections)} sections from {args.statement_csv.name}")

    holdings = extract_open_positions(sections)
    purchase_dates = extract_purchase_dates(sections)
    cash = extract_cash_by_currency(sections)

    write_positions_csv(
        holdings, purchase_dates, args.home_dir / "positions.csv", args.dry_run
    )
    print_yaml_cash_suggestion(cash)

    if not args.no_transactions:
        trades = extract_trades(sections)
        deposits = extract_deposits_withdrawals(sections)
        update_transactions_csv(
            trades + deposits, args.home_dir / "transactions.csv", args.dry_run
        )

    return 0


if __name__ == "__main__":
    sys.exit(main())
