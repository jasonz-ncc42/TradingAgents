"""Tests for tradingagents.dataflows.transactions — load + derived signals."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from tradingagents.dataflows import transactions as tx


def _write_transactions(tmp_path: Path, rows: list[str]) -> Path:
    p = tmp_path / "transactions.csv"
    header = "date,symbol,action,quantity,price,currency,asset_class,proceeds,commission,notes"
    p.write_text(header + "\n" + "\n".join(rows) + "\n", encoding="utf-8")
    return p


@pytest.fixture
def isolated_tx(tmp_path, monkeypatch):
    """Point the loader at a temp dir for each test."""
    monkeypatch.setenv("TRADINGAGENTS_TRANSACTIONS_PATH", str(tmp_path / "transactions.csv"))
    return tmp_path


@pytest.mark.unit
def test_load_missing_file_returns_empty(isolated_tx):
    assert tx.load_transactions() == []


@pytest.mark.unit
def test_load_basic(isolated_tx):
    _write_transactions(isolated_tx, [
        "2026-05-04,-,deposit,,,AUD,Cash,5000,0,Electronic Fund Transfer",
        "2026-05-06,DRAM,buy,50,48.99,USD,Stocks,-2449.5,-1.00,",
    ])
    rows = tx.load_transactions()
    assert len(rows) == 2
    assert rows[0]["action"] == "deposit"
    assert rows[1]["symbol"] == "DRAM"
    assert rows[1]["quantity"] == 50.0
    assert rows[1]["price"] == 48.99


@pytest.mark.unit
def test_aging_basic():
    txs = [
        {"date": "2026-05-06", "symbol": "DRAM", "action": "buy",
         "quantity": 50, "price": 48.99},
        {"date": "2026-05-08", "symbol": "DRAM", "action": "buy",
         "quantity": 25, "price": 50.00},
    ]
    out = tx.derive_position_aging(txs, today=date(2026, 5, 9))
    assert out["DRAM"]["first_buy"] == "2026-05-06"   # earliest wins
    assert out["DRAM"]["age_days"] == 3
    assert out["DRAM"]["shares_net"] == 75
    assert out["DRAM"]["buy_count"] == 2


@pytest.mark.unit
def test_aging_handles_partial_sell():
    txs = [
        {"date": "2026-04-01", "symbol": "NVDA", "action": "buy",
         "quantity": 100, "price": 130},
        {"date": "2026-05-09", "symbol": "NVDA", "action": "sell",
         "quantity": 30, "price": 145},
    ]
    out = tx.derive_position_aging(txs, today=date(2026, 5, 9))
    # Aging clock anchored to first buy, NOT the partial sell
    assert out["NVDA"]["age_days"] == 38
    assert out["NVDA"]["shares_net"] == 70
    assert out["NVDA"]["buy_count"] == 1
    assert out["NVDA"]["sell_count"] == 1


@pytest.mark.unit
def test_cgt_au_pre_threshold():
    aging = {"DRAM": {"age_days": 3, "first_buy": "2026-05-06"}}
    tax = {"jurisdiction": "AU"}
    out = tx.derive_cgt_status(aging, tax)
    assert out["DRAM"]["days_to_long_term"] == 362
    assert out["DRAM"]["is_long_term"] is False


@pytest.mark.unit
def test_cgt_au_post_threshold():
    aging = {"AAPL": {"age_days": 400, "first_buy": "2025-04-01"}}
    tax = {"jurisdiction": "AU", "cgt_discount_threshold_days": 365}
    out = tx.derive_cgt_status(aging, tax)
    assert out["AAPL"]["days_to_long_term"] == 0
    assert out["AAPL"]["is_long_term"] is True


@pytest.mark.unit
def test_cgt_non_au_returns_empty():
    aging = {"DRAM": {"age_days": 3}}
    assert tx.derive_cgt_status(aging, {"jurisdiction": "US"}) == {}
    assert tx.derive_cgt_status(aging, {}) == {}


@pytest.mark.unit
def test_deposit_cadence_recent_deployment_mode():
    txs = [
        {"date": "2026-04-04", "symbol": "-", "action": "deposit",
         "quantity": None, "price": None, "proceeds": 5000},
        {"date": "2026-05-07", "symbol": "-", "action": "deposit",
         "quantity": None, "price": None, "proceeds": 15000},
    ]
    out = tx.derive_deposit_cadence(txs, today=date(2026, 5, 9), recency_window_days=30)
    assert out["total_deposited_to_date"] == 20000
    assert out["deposits_in_window"] == 15000  # only May 7 is within 30d of May 9
    assert out["deposit_count_in_window"] == 1
    assert out["last_deposit_date"] == "2026-05-07"
    assert out["days_since_last_deposit"] == 2


@pytest.mark.unit
def test_derive_signals_full_path(isolated_tx):
    _write_transactions(isolated_tx, [
        "2026-05-04,-,deposit,,,AUD,Cash,5000,0,",
        "2026-05-06,DRAM,buy,50,48.99,USD,Stocks,-2449.5,-1.00,",
        "2026-05-07,-,deposit,,,AUD,Cash,15000,0,",
    ])
    out = tx.derive_signals(
        tax={"jurisdiction": "AU"},
        today=date(2026, 5, 9),
    )
    assert out["_present"] is True
    assert out["aging"]["DRAM"]["age_days"] == 3
    assert out["cgt"]["DRAM"]["days_to_long_term"] == 362
    assert out["deposit"]["total_deposited_to_date"] == 20000


@pytest.mark.unit
def test_derive_signals_missing_file_no_crash(tmp_path, monkeypatch):
    monkeypatch.setenv(
        "TRADINGAGENTS_TRANSACTIONS_PATH", str(tmp_path / "does-not-exist.csv")
    )
    out = tx.derive_signals(tax={"jurisdiction": "AU"})
    assert out == {"aging": {}, "cgt": {}, "deposit": {}, "_present": False}
