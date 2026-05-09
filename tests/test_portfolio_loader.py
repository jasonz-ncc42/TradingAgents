"""Unit tests for the file-based portfolio loader.

No LLM, no network — yfinance calls are patched so tests run offline. Each
test isolates the portfolio dir via TRADINGAGENTS_PORTFOLIO_DIR + tmp_path
so it cannot read or pollute the real ~/.tradingagents/ files.
"""
from __future__ import annotations

import os
import time
from unittest.mock import patch

import pytest

from tradingagents.dataflows import portfolio


@pytest.fixture(autouse=True)
def _clear_caches():
    """yfinance helpers are @lru_cache'd — wipe between tests."""
    portfolio._last_price.cache_clear()
    portfolio._fx_rate.cache_clear()


@pytest.fixture
def isolated_portfolio_dir(tmp_path, monkeypatch):
    """Point the loader at a clean tmp dir for the test."""
    monkeypatch.setenv("TRADINGAGENTS_PORTFOLIO_DIR", str(tmp_path))
    monkeypatch.delenv("TRADINGAGENTS_PORTFOLIO_PATH", raising=False)
    monkeypatch.delenv("TRADINGAGENTS_POSITIONS_PATH", raising=False)
    return tmp_path


@pytest.mark.unit
@pytest.mark.usefixtures("isolated_portfolio_dir")
def test_empty_load_when_no_files():
    p = portfolio._load_portfolio()
    assert p["_source"] == "empty"
    assert p["holdings"] == {}
    assert p["cash_by_ccy"] == {}
    assert p["base_currency"] == "USD"
    assert p["_stale_hours"] is None


@pytest.mark.unit
def test_csv_load_basic(isolated_portfolio_dir):
    (isolated_portfolio_dir / "positions.csv").write_text(
        "symbol,quantity,avg_cost,currency,as_of\n"
        "NVDA,100,135.50,USD,2026-05-04\n"
        "VAS.AX,500,92.30,AUD,2026-05-04\n"
    )
    p = portfolio._load_portfolio()
    assert p["_source"] == "csv"
    assert set(p["holdings"].keys()) == {"NVDA", "VAS.AX"}
    nvda = p["holdings"]["NVDA"]
    assert nvda["shares"] == 100.0
    assert nvda["cost_basis"] == 135.50
    assert nvda["currency"] == "USD"
    assert nvda["purchased_on"] == "2026-05-04"


@pytest.mark.unit
def test_csv_skips_comment_rows(isolated_portfolio_dir):
    (isolated_portfolio_dir / "positions.csv").write_text(
        "symbol,quantity,avg_cost\n"
        "# this is a comment row,0,0\n"
        "NVDA,10,100\n"
        "#another,99,99\n"
    )
    p = portfolio._load_portfolio()
    assert list(p["holdings"].keys()) == ["NVDA"]


@pytest.mark.unit
def test_csv_skips_zero_quantity_and_blank_symbol(isolated_portfolio_dir):
    (isolated_portfolio_dir / "positions.csv").write_text(
        "symbol,quantity,avg_cost\n"
        "NVDA,100,135.50\n"
        "ZERO,0,200\n"
        ",50,100\n"
    )
    p = portfolio._load_portfolio()
    assert list(p["holdings"].keys()) == ["NVDA"]


@pytest.mark.unit
def test_csv_currency_defaults_to_base(isolated_portfolio_dir):
    (isolated_portfolio_dir / "positions.csv").write_text(
        "symbol,quantity,avg_cost\nNVDA,10,100\n"
    )
    (isolated_portfolio_dir / "portfolio.yaml").write_text(
        "base_currency: USD\ncash: {USD: 5000}\n"
    )
    p = portfolio._load_portfolio()
    assert p["holdings"]["NVDA"]["currency"] == "USD"


@pytest.mark.unit
def test_csv_plus_yaml_combined(isolated_portfolio_dir):
    (isolated_portfolio_dir / "positions.csv").write_text(
        "symbol,quantity,avg_cost,currency\nNVDA,10,100,USD\n"
    )
    (isolated_portfolio_dir / "portfolio.yaml").write_text(
        "base_currency: USD\ncash: {USD: 5000, AUD: 50000}\n"
    )
    p = portfolio._load_portfolio()
    assert p["_source"] == "csv+yaml"
    assert p["cash_by_ccy"] == {"USD": 5000.0, "AUD": 50000.0}
    assert p["holdings"]["NVDA"]["shares"] == 10


@pytest.mark.unit
def test_yaml_legacy_holdings_fallback(isolated_portfolio_dir):
    """When positions.csv is absent, yaml.holdings still works (legacy path)."""
    (isolated_portfolio_dir / "portfolio.yaml").write_text(
        "base_currency: USD\n"
        "cash: {USD: 1000}\n"
        "holdings:\n  NVDA: {shares: 5, cost_basis: 200}\n"
    )
    p = portfolio._load_portfolio()
    assert p["_source"] == "yaml-legacy"
    assert p["holdings"]["NVDA"]["shares"] == 5


@pytest.mark.unit
def test_yaml_only_cash_no_holdings(isolated_portfolio_dir):
    (isolated_portfolio_dir / "portfolio.yaml").write_text(
        "base_currency: USD\ncash: {USD: 1000}\n"
    )
    p = portfolio._load_portfolio()
    assert p["_source"] == "yaml"
    assert p["holdings"] == {}
    assert p["cash_by_ccy"] == {"USD": 1000.0}


@pytest.mark.unit
def test_csv_preferred_over_yaml_holdings(isolated_portfolio_dir):
    """CSV wins over yaml.holdings when both are present."""
    (isolated_portfolio_dir / "positions.csv").write_text(
        "symbol,quantity,avg_cost\nAAPL,1,150\n"
    )
    (isolated_portfolio_dir / "portfolio.yaml").write_text(
        "base_currency: USD\ncash: {}\n"
        "holdings:\n  NVDA: {shares: 99, cost_basis: 99}\n"
    )
    p = portfolio._load_portfolio()
    assert list(p["holdings"].keys()) == ["AAPL"]
    assert "NVDA" not in p["holdings"]


@pytest.mark.unit
def test_staleness_warning_triggers(isolated_portfolio_dir):
    csv = isolated_portfolio_dir / "positions.csv"
    csv.write_text("symbol,quantity,avg_cost\nNVDA,10,100\n")
    old = time.time() - 72 * 3600
    os.utime(csv, (old, old))
    p = portfolio._load_portfolio()
    assert p["_stale_hours"] is not None
    assert p["_stale_hours"] > 48


@pytest.mark.unit
def test_staleness_silent_when_fresh(isolated_portfolio_dir):
    csv = isolated_portfolio_dir / "positions.csv"
    csv.write_text("symbol,quantity,avg_cost\nNVDA,10,100\n")
    p = portfolio._load_portfolio()
    assert p["_stale_hours"] is None


@pytest.mark.unit
def test_malformed_yaml_falls_through_silently(isolated_portfolio_dir):
    (isolated_portfolio_dir / "portfolio.yaml").write_text(
        "this is: not: valid: yaml: at: all: [unclosed"
    )
    p = portfolio._load_portfolio()
    assert p["_source"] == "empty"
    assert p["holdings"] == {}


@pytest.mark.unit
def test_buying_power_native_only():
    bp = portfolio._compute_buying_power({"USD": 5000}, "USD")
    assert bp["native"] == 5000
    assert bp["convertible"] == 0
    assert bp["total"] == 5000
    assert bp["sources"] == []


@pytest.mark.unit
def test_buying_power_fx_conversion():
    with patch.object(portfolio, "_fx_rate", return_value=0.65):
        bp = portfolio._compute_buying_power({"USD": 1000, "AUD": 50000}, "USD")
    assert bp["native"] == 1000
    assert abs(bp["convertible"] - 32500) < 1
    assert abs(bp["total"] - 33500) < 1
    assert len(bp["sources"]) == 1
    assert bp["sources"][0]["ccy"] == "AUD"


@pytest.mark.unit
def test_buying_power_fx_unavailable_falls_back_gracefully():
    with patch.object(portfolio, "_fx_rate", return_value=None):
        bp = portfolio._compute_buying_power({"USD": 1000, "AUD": 50000}, "USD")
    assert bp["native"] == 1000
    assert bp["convertible"] == 0
    assert bp["total"] == 1000
    assert bp["sources"][0]["converted"] is None


@pytest.mark.unit
def test_ticker_currency_heuristic():
    assert portfolio._ticker_currency("NVDA") == "USD"
    assert portfolio._ticker_currency("VAS.AX") == "AUD"
    assert portfolio._ticker_currency("0700.HK") == "HKD"
    assert portfolio._ticker_currency("LLOY.L") == "GBP"
    assert portfolio._ticker_currency("UNKNOWN.XX", default="EUR") == "EUR"


@pytest.mark.unit
@pytest.mark.usefixtures("isolated_portfolio_dir")
def test_summary_runs_with_empty_portfolio():
    """No holdings, no cash → returns clean-slate note, doesn't crash."""
    out = portfolio.get_portfolio_summary("2026-05-04")
    assert "No positions or cash on file" in out


@pytest.mark.unit
def test_summary_renders_stale_warning(isolated_portfolio_dir):
    csv = isolated_portfolio_dir / "positions.csv"
    csv.write_text("symbol,quantity,avg_cost\nNVDA,10,100\n")
    old = time.time() - 72 * 3600
    os.utime(csv, (old, old))
    with patch.object(portfolio, "_last_price", return_value=200.0):
        out = portfolio.get_portfolio_summary("2026-05-04")
    assert "stale" in out.lower()
    assert "⚠" in out


@pytest.mark.unit
def test_position_not_held_renders_clean_slate(isolated_portfolio_dir):
    (isolated_portfolio_dir / "portfolio.yaml").write_text(
        "base_currency: USD\ncash: {USD: 5000}\n"
    )
    out = portfolio.get_position("AAPL", "2026-05-04")
    assert "No existing position" in out
    assert "AAPL" in out


@pytest.mark.unit
def test_position_held_renders_pnl(isolated_portfolio_dir):
    (isolated_portfolio_dir / "positions.csv").write_text(
        "symbol,quantity,avg_cost,currency\nNVDA,10,100,USD\n"
    )
    (isolated_portfolio_dir / "portfolio.yaml").write_text(
        "base_currency: USD\ncash: {USD: 5000}\n"
    )
    with patch.object(portfolio, "_last_price", return_value=150.0):
        out = portfolio.get_position("NVDA", "2026-05-04")
    assert "Shares held: 10" in out
    assert "Cost basis: $100.00" in out
    # 10 shares * (150 - 100) = 500 unrealized
    assert "$500" in out
