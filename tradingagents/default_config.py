import os

_TRADINGAGENTS_HOME = os.path.join(os.path.expanduser("~"), ".tradingagents")


def account_mode() -> str:
    """Return ``'live'`` or ``'paper'`` to segregate logs/reports per broker mode.

    Resolution order:
      1. ``TRADINGAGENTS_ACCOUNT_MODE`` env (explicit override).
      2. ``IBKR_PORT`` env: 4001/7496 → live, 4002/7497 → paper.
      3. Default ``paper`` (safer when neither is set / not using IBKR).

    Used by ``results_dir`` so live and paper runs never share a log folder
    or per-run report tree.
    """
    explicit = (os.getenv("TRADINGAGENTS_ACCOUNT_MODE") or "").lower()
    if explicit in ("live", "paper"):
        return explicit
    if os.getenv("IBKR_PORT") in ("4001", "7496"):
        return "live"
    return "paper"


DEFAULT_CONFIG = {
    "project_dir": os.path.abspath(os.path.join(os.path.dirname(__file__), ".")),
    "results_dir": os.getenv(
        "TRADINGAGENTS_RESULTS_DIR",
        os.path.join(_TRADINGAGENTS_HOME, "logs", account_mode()),
    ),
    "data_cache_dir": os.getenv("TRADINGAGENTS_CACHE_DIR", os.path.join(_TRADINGAGENTS_HOME, "cache")),
    "memory_log_path": os.getenv(
        "TRADINGAGENTS_MEMORY_LOG_PATH",
        os.path.join(_TRADINGAGENTS_HOME, "memory", account_mode(), "trading_memory.md"),
    ),
    # Optional cap on the number of resolved memory log entries. When set,
    # the oldest resolved entries are pruned once this limit is exceeded.
    # Pending entries are never pruned. None disables rotation entirely.
    "memory_log_max_entries": None,
    # Reflection scoring window in TRADING days from trade_date. Used to
    # compute raw + alpha-vs-SPY return that feeds the memory log REFLECTION.
    # Should match intended holding horizon: months-pace = 63-126,
    # long-term = 252. Pending entries auto-resolve once this window of
    # post-trade price data exists.
    "reflection_holding_days": 126,
    # LLM settings
    "llm_provider": "openai",
    "deep_think_llm": "gpt-5.4",
    "quick_think_llm": "gpt-5.4-mini",
    # When None, each provider's client falls back to its own default endpoint
    # (api.openai.com for OpenAI, generativelanguage.googleapis.com for Gemini, ...).
    # The CLI overrides this per provider when the user picks one. Keeping a
    # provider-specific URL here would leak (e.g. OpenAI's /v1 was previously
    # being forwarded to Gemini, producing malformed request URLs).
    "backend_url": None,
    # Provider-specific thinking configuration
    "google_thinking_level": None,      # "high", "minimal", etc.
    "openai_reasoning_effort": None,    # "medium", "high", "low"
    "anthropic_effort": None,           # "high", "medium", "low"
    # Checkpoint/resume: when True, LangGraph saves state after each node
    # so a crashed run can resume from the last successful step.
    "checkpoint_enabled": False,
    # Output language for analyst reports and final decision
    # Internal agent debate stays in English for reasoning quality
    "output_language": "English",
    # Debate and discussion settings
    "max_debate_rounds": 1,
    "max_risk_discuss_rounds": 1,
    "max_recur_limit": 100,
    # Data vendor configuration
    # Category-level configuration (default for all tools in category)
    "data_vendors": {
        "core_stock_apis": "yfinance",        # Options: alpha_vantage, yfinance
        "technical_indicators": "yfinance",   # Options: alpha_vantage, yfinance
        "fundamental_data": "yfinance",       # Options: alpha_vantage, yfinance, finnhub (snapshot only)
        "news_data": "finnhub",               # Options: alpha_vantage, yfinance, finnhub (free tier — best free news quality)
        "estimate_revisions": "yfinance",     # Options: yfinance
        "macro_data": "fred",                 # Options: fred (requires FRED_API_KEY)
        "personal_portfolio": "personal",     # Reads ~/.tradingagents/portfolio.yaml
    },
    # Tool-level configuration (takes precedence over category-level)
    "tool_vendors": {
        # Finnhub free tier returns 100+ ratios for `get_fundamentals` vs ~30
        # for yfinance — use it for the snapshot. Statements still go through
        # yfinance since Finnhub gates them to paid tier.
        "get_fundamentals": "finnhub",
    },
}
