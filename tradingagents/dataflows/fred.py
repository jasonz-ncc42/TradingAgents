"""FRED data vendor — macro regime indicators.

Pulls Federal Reserve Economic Data series via the official `fredapi` package.
Free with `FRED_API_KEY`. Rate limit: 120 req/min.

Used by news / sector-rotation analysts to ground decisions in macro regime
(yield curve, USD, credit spreads, inflation, oil, copper, Fed funds, labor).
"""
import os
from datetime import datetime, timedelta
from typing import Annotated

import pandas as pd
from fredapi import Fred

# Curated indicator catalog. All series IDs verified valid on FRED as of 2026-05.
REGIME_SERIES: dict[str, tuple[str, str, str]] = {
    # name              series_id         label                                  freq
    "yc_10y3m":        ("T10Y3M",        "10Y - 3M Treasury spread (yield curve)", "daily"),
    "yc_10y2y":        ("T10Y2Y",        "10Y - 2Y Treasury spread",               "daily"),
    "usd_broad":       ("DTWEXBGS",      "USD Broad Trade-Weighted index",         "daily"),
    "hy_oas":          ("BAMLH0A0HYM2",  "High-yield credit OAS",                  "daily"),
    "ig_oas":          ("BAMLC0A0CM",    "Investment-grade credit OAS",            "daily"),
    "be_10y":          ("T10YIE",        "10Y inflation breakeven",                "daily"),
    "wti":             ("DCOILWTICO",    "WTI crude oil ($/bbl)",                  "daily"),
    "ffr_eff":         ("DFF",           "Fed funds effective rate",               "daily"),
    "ffr_upper":       ("DFEDTARU",      "Fed funds target upper bound",           "daily"),
    "ffr_lower":       ("DFEDTARL",      "Fed funds target lower bound",           "daily"),
    "cpi":             ("CPIAUCSL",      "CPI (headline, SA)",                     "monthly"),
    "unrate":          ("UNRATE",        "Unemployment rate",                      "monthly"),
    "umich_sentiment": ("UMCSENT",       "U-Michigan consumer sentiment",          "monthly"),
    "copper":          ("PCOPPUSDM",     "Copper ($/MT, monthly)",                 "monthly"),
}

_CLIENT: Fred | None = None


def _client() -> Fred:
    global _CLIENT
    if _CLIENT is None:
        key = os.getenv("FRED_API_KEY")
        if not key:
            raise ValueError("FRED_API_KEY environment variable is not set.")
        _CLIENT = Fred(api_key=key)
    return _CLIENT


def _zscore(s: pd.Series, window_days: int) -> float | None:
    """Latest z-score over rolling window. None if insufficient history."""
    s = s.dropna()
    if len(s) < window_days // 2:
        return None
    tail = s.tail(window_days)
    std = tail.std()
    if not std or pd.isna(std):
        return None
    return float((s.iloc[-1] - tail.mean()) / std)


def _yoy(s: pd.Series, freq: str) -> float | None:
    """Latest YoY % change. Daily → 252 lag, monthly → 12 lag."""
    s = s.dropna()
    lag = 252 if freq == "daily" else 12
    if len(s) < lag + 1:
        return None
    prior = s.iloc[-lag - 1]
    if not prior or pd.isna(prior) or prior == 0:
        return None
    return float((s.iloc[-1] - prior) / abs(prior) * 100)


def get_macro_series(
    name: Annotated[str, "indicator key from REGIME_SERIES"],
    start_date: Annotated[str | None, "yyyy-mm-dd; defaults to 5y back"] = None,
) -> str:
    """Single FRED series with summary stats."""
    if name not in REGIME_SERIES:
        return (
            f"## Unknown macro indicator '{name}'. "
            f"Available: {', '.join(REGIME_SERIES.keys())}"
        )
    series_id, label, freq = REGIME_SERIES[name]
    start = start_date or (datetime.now() - timedelta(days=5 * 365)).strftime("%Y-%m-%d")
    s = _client().get_series(series_id, observation_start=start).dropna()
    if s.empty:
        return f"## No FRED data for {label} ({series_id})"

    latest = float(s.iloc[-1])
    z5y = _zscore(s, 252 * 5 if freq == "daily" else 12 * 5)
    yoy = _yoy(s, freq)

    out = [
        f"# {label} (FRED: {series_id}, {freq})",
        f"- Latest ({s.index[-1].strftime('%Y-%m-%d')}): {latest:.4f}",
        f"- YoY change: {yoy:.2f}%" if yoy is not None else "- YoY: n/a (insufficient history)",
        f"- 5y z-score: {z5y:+.2f}" if z5y is not None else "- 5y z-score: n/a",
        f"- 5y range: {float(s.min()):.4f} → {float(s.max()):.4f}",
    ]
    return "\n".join(out)


def get_macro_regime(
    curr_date: Annotated[str | None, "current date yyyy-mm-dd (informational only)"] = None,
) -> str:
    """Compact macro-regime dashboard across all curated indicators.

    Returns a single formatted block with latest value + YoY + 5y z-score for
    each. Designed for analyst LLMs to ingest as one paragraph rather than
    fan-out across 14 series calls.
    """
    fred = _client()
    start_daily = (datetime.now() - timedelta(days=6 * 365)).strftime("%Y-%m-%d")
    rows = []
    errors = []

    for key, (sid, label, freq) in REGIME_SERIES.items():
        try:
            s = fred.get_series(sid, observation_start=start_daily).dropna()
            if s.empty:
                rows.append((key, label, freq, None, None, None, None))
                continue
            latest = float(s.iloc[-1])
            yoy = _yoy(s, freq)
            z5 = _zscore(s, 252 * 5 if freq == "daily" else 12 * 5)
            asof = s.index[-1].strftime("%Y-%m-%d")
            rows.append((key, label, freq, latest, yoy, z5, asof))
        except Exception as e:
            errors.append(f"{key} ({sid}): {e}")
            rows.append((key, label, freq, None, None, None, None))

    out = [f"# Macro Regime Dashboard (as of {curr_date or 'latest'})\n"]
    out.append(
        "| Indicator | As of | Latest | YoY % | 5y z-score | Freq |"
    )
    out.append("|---|---|---:|---:|---:|---|")
    for _key, label, freq, latest, yoy, z5, asof in rows:
        latest_s = f"{latest:.4f}" if latest is not None else "n/a"
        yoy_s = f"{yoy:+.2f}" if yoy is not None else "n/a"
        z5_s = f"{z5:+.2f}" if z5 is not None else "n/a"
        out.append(f"| {label} | {asof or 'n/a'} | {latest_s} | {yoy_s} | {z5_s} | {freq} |")

    out.append("")
    out.append(
        "Interpretation cues:\n"
        "- Yield curve (10Y-3M) inverted (negative) historically precedes recessions ~12mo lead.\n"
        "- HY OAS > 5% signals credit stress; widening trend bearish for cyclicals.\n"
        "- USD broad rising = headwind for US multinationals + commodities.\n"
        "- Copper z-score > +1 + WTI z-score > +1 = pro-cyclical regime (good for energy/materials).\n"
        "- Fed funds target above neutral (~3-3.5%) = restrictive policy, late cycle.\n"
        "- Unemployment rising z-score > +0.5 from trough = labor weakening, defensive rotation."
    )
    if errors:
        out.append(f"\n_Errors fetching: {', '.join(errors)}_")
    return "\n".join(out)
