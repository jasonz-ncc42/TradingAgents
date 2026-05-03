"""Instrument metadata helpers — used by analyst nodes to branch tool sets.

Currently only ETF detection. The classifier prefers yfinance's ``quoteType``
field (cheap, cached) and falls back to a small hard-coded set of well-known
ETFs in case yfinance is unreachable.
"""
from __future__ import annotations

from functools import lru_cache

import yfinance as yf

from ._log import get_logger

# Hard-coded fallback for offline / yfinance-down scenarios. Keep small —
# the yfinance lookup is the source of truth.
_KNOWN_ETFS = frozenset({
    "SPY", "IVV", "VOO", "QQQ", "DIA", "IWM",
    "XLK", "XLE", "XLF", "XLV", "XLI", "XLY", "XLP", "XLU", "XLB", "XLRE", "XLC",
    "SOXX", "SMH", "XBI", "IBB",
    "TQQQ", "SQQQ", "UPRO", "SPXU",
    "VNQ", "VEU", "VTI", "VWO", "EFA", "EEM",
    "GLD", "SLV", "USO", "UNG",
    "ARKK", "ARKG", "ARKW", "ARKQ", "ARKX",
    "LQD", "HYG", "TLT", "AGG", "BND",
})


@lru_cache(maxsize=256)
def is_etf(ticker: str) -> bool:
    """True if the ticker is an ETF or mutual fund.

    Result is cached for the process lifetime to avoid repeat yfinance calls.
    """
    log = get_logger()
    sym = ticker.upper().strip()
    try:
        info = yf.Ticker(sym).info or {}
        qt = (info.get("quoteType") or "").upper()
        if qt:
            verdict = qt in ("ETF", "MUTUALFUND")
            log.info("is_etf(%s): yfinance quoteType=%s → %s", sym, qt, verdict)
            return verdict
    except Exception as e:
        log.warning("is_etf(%s): yfinance lookup failed (%s) — falling back to known list", sym, e)
    fallback = sym in _KNOWN_ETFS
    log.info("is_etf(%s): hardcoded list → %s", sym, fallback)
    return fallback
