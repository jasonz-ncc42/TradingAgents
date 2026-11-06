#!/usr/bin/env python
"""Headless single-ticker TradingAgents DD run — personal fork tooling.

Driven by the InvestmentVault `tradingagents-dd` skill. Produces one raw
5-stage report per ticker; the vault skill curates it into a research note.

Usage:
    python scripts/dd_run.py <TICKER> [YYYY-MM-DD]

If the date is omitted, today is used. The runner chdirs to the repo root so
`.env` loads and `reports/` writes land here regardless of the caller's cwd.

Env overrides (optional):
    TA_DEEP_MODEL   deep-think model   (default: gpt-5.4-mini)
    TA_QUICK_MODEL  quick-think model  (default: gpt-5.4-mini)
    TA_ROUNDS       max debate rounds  (default: 1)
    TA_PROVIDER     llm provider       (default: openai; e.g. deepseek, anthropic, google)
    TA_BASE_URL     provider endpoint  (default: None → provider client default;
                                        e.g. https://api.deepseek.com)

Output:
    reports/<TICKER>_<timestamp>/   raw report (1_analysts .. 5_portfolio)
    stdout: final decision + report path; non-zero exit on bad args.
"""

import datetime
import os
import sys
from pathlib import Path

# chdir to repo root (scripts/ is one level down) before anything reads cwd.
REPO = Path(__file__).resolve().parent.parent
os.chdir(REPO)

from dotenv import load_dotenv

load_dotenv()  # REPO/.env — LLM API keys; never copied into the vault

from tradingagents.graph.trading_graph import TradingAgentsGraph
from tradingagents.default_config import DEFAULT_CONFIG
from cli.main import save_report_to_disk


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: dd_run.py <TICKER> [YYYY-MM-DD]", file=sys.stderr)
        return 2
    ticker = sys.argv[1].upper()
    date = sys.argv[2] if len(sys.argv) > 2 else datetime.date.today().isoformat()

    config = DEFAULT_CONFIG.copy()
    config["deep_think_llm"] = os.environ.get("TA_DEEP_MODEL", "gpt-5.4-mini")
    config["quick_think_llm"] = os.environ.get("TA_QUICK_MODEL", "gpt-5.4-mini")
    config["max_debate_rounds"] = int(os.environ.get("TA_ROUNDS", "1"))
    if os.environ.get("TA_PROVIDER"):
        config["llm_provider"] = os.environ["TA_PROVIDER"].lower()
    if os.environ.get("TA_BASE_URL"):
        config["backend_url"] = os.environ["TA_BASE_URL"]
    config["data_vendors"] = {
        "core_stock_apis": "yfinance",
        "technical_indicators": "yfinance",
        "fundamental_data": "yfinance",
        "news_data": "yfinance",
    }

    print(
        f"=== TradingAgents DD: {ticker} @ {date} "
        f"({config['llm_provider']}/{config['deep_think_llm']}, {config['max_debate_rounds']} round) ===",
        flush=True,
    )
    ta = TradingAgentsGraph(debug=True, config=config)
    final_state, decision = ta.propagate(ticker, date)

    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    save_path = Path("reports") / f"{ticker}_{ts}"
    report_file = save_report_to_disk(final_state, ticker, save_path)

    print(f"\n=== DECISION: {decision} ===", flush=True)
    print(f"=== REPORT: {report_file} ===", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
