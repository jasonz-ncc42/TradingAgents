#!/usr/bin/env python3
"""Smoke-test IBKR Gateway connection.

Run AFTER Gateway is logged in (paper port 4002 by default).

Usage:
    uv run python scripts/test-ibkr.py
"""

from __future__ import annotations

import sys
import traceback

from dotenv import load_dotenv

load_dotenv()

from tradingagents.dataflows.ibkr import (  # noqa: E402
    _client,
    get_stock,
    get_fundamentals,
    get_news,
    get_estimate_revisions,
)


def section(label: str) -> None:
    print(f"\n=== {label} ===")


def safe(label: str, fn, *args, **kwargs) -> None:
    section(label)
    try:
        out = fn(*args, **kwargs)
        print(out[:800])
        if len(out) > 800:
            print(f"... [truncated, {len(out)} chars total]")
    except Exception as e:  # noqa: BLE001
        print(f"FAIL: {type(e).__name__}: {e}")
        traceback.print_exc(limit=3)


def main() -> int:
    section("Connection")
    try:
        ib = _client()
    except Exception as e:  # noqa: BLE001
        print(f"FAIL to connect: {type(e).__name__}: {e}")
        print("\nCheck:")
        print("  1. IB Gateway running and logged in")
        print("  2. Configure -> Settings -> API -> 'Enable ActiveX and Socket Clients' checked")
        print("  3. Port matches IBKR_PORT in .env (paper=4002, live=4001)")
        print("  4. 'Trusted IPs' includes 127.0.0.1 (or 'Allow connections from localhost only' set)")
        return 1

    print(f"connected      = {ib.isConnected()}")
    print(f"server_version = {ib.client.serverVersion()}")
    print(f"accounts       = {ib.managedAccounts()}")

    safe("get_stock(NVDA, 5d)", get_stock, "NVDA", "2026-04-28", "2026-05-03")
    safe("get_fundamentals(NVDA)", get_fundamentals, "NVDA", "2026-05-03")
    safe("get_news(NVDA)", get_news, "NVDA", "2026-04-28", "2026-05-03")
    safe("get_estimate_revisions(NVDA)", get_estimate_revisions, "NVDA", "2026-05-03")

    section("Account snapshot (raw IB)")
    try:
        for v in ib.accountValues()[:10]:
            print(f"  {v.tag:25s} {v.value:>15s} {v.currency or '-'}")
        print(f"  positions: {len(ib.positions())}")
    except Exception as e:  # noqa: BLE001
        print(f"FAIL: {type(e).__name__}: {e}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
